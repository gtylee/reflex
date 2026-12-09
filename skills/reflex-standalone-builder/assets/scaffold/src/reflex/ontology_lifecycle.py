"""Event-driven ontology discovery, validation replay, and explicit approval.

The lifecycle deliberately separates deterministic profiling from build-time
semantic authoring. Profiles and authoring requests enter the local event
ledger; registered Reactions emit findings. Candidate ontology versions are
never activated until dependent validation Reactions have replayed against
the current source snapshot and a person explicitly approves them.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

from reflex.chat_providers import CodexCliChat, OpenAIResponsesChat
from reflex.contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from reflex.core.models.events import NativeEvent, ObservationEvent, stable_id
from reflex.core.storage import EventStore, StateStore
from reflex.ontology_discovery import (OntologyProposal, OntologyProposalError,
    author_proposal, candidate_record, canonical_digest, validate_proposal, write_json)
from reflex.ontology_sources import SourceBundle, materialize_hypothesis, profile_sources
from reflex.registry import FunctionRegistry
from reflex.runtime import ReactionRuntime


def schema_digest(bundle: SourceBundle) -> str:
    """Hash the profile schema separately from row content and inferred values."""
    schema = [{"table": table.name, "format": table.source_format,
        "fields": [{"name": field.name, "type": field.inferred_type}
                   for field in table.fields]}
        for table in bundle.catalog.tables]
    encoded = json.dumps(schema, sort_keys=True, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()


def _key(dataset_id: str, suffix: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9_.-]+", "_", dataset_id).strip("_.-")
    if not normalized:
        raise ValueError("dataset ID must contain letters or numbers")
    return f"ontology-lifecycle:{normalized}:{suffix}"


def _schema_projection(bundle: SourceBundle) -> list[dict[str, Any]]:
    return [{"table": table.name, "rows": table.sampled_rows,
        "fields": [{"name": field.name, "type": field.inferred_type,
                    "nulls": field.null_count, "distinct": field.distinct_count,
                    "key_candidate": field.primary_key_candidate}
                   for field in table.fields]}
        for table in bundle.catalog.tables]


class OntologyLifecycle:
    """Persist one dataset's profile, candidate, replay, and approval history."""

    def __init__(self, workspace: str | Path, dataset_id: str = "default", *, sample_limit: int = 5000):
        if not dataset_id.strip() or len(dataset_id) > 120:
            raise ValueError("dataset ID must contain 1 to 120 characters")
        self.workspace = Path(workspace).expanduser().resolve()
        self.dataset_id = dataset_id
        self.sample_limit = sample_limit
        self.workspace.mkdir(parents=True, exist_ok=True)
        (self.workspace / "profiles").mkdir(exist_ok=True)
        (self.workspace / "candidates").mkdir(exist_ok=True)
        self.ledger_path = self.workspace / "lifecycle-events.duckdb"
        self.state_path = self.workspace / "lifecycle-state.sqlite"

    def _bundle(self, paths: list[str | Path]) -> SourceBundle:
        return profile_sources(paths, sample_limit=self.sample_limit)

    def _current_profile(self) -> dict[str, Any]:
        path = self.workspace / "current-profile.json"
        if not path.is_file():
            raise FileNotFoundError("profile the source before staging or replaying ontology")
        return json.loads(path.read_text(encoding="utf-8"))

    def _candidate_path(self, candidate_id: str) -> Path:
        if not re.fullmatch(r"ontology-lifecycle-[a-f0-9]{20}", candidate_id):
            raise ValueError("invalid ontology candidate ID")
        return self.workspace / "candidates" / f"{candidate_id}.json"

    @staticmethod
    def _event_time(store: EventStore, event_id: str) -> datetime:
        for event in store.all_events():
            if event.event_id == event_id:
                return event.event_time
        return datetime.now(timezone.utc)

    @staticmethod
    def _observations(store: EventStore, event_ids: tuple[str, ...]) -> list[ObservationEvent]:
        selected = set(event_ids)
        return [event for event in store.all_events()
                if isinstance(event, ObservationEvent) and event.event_id in selected]

    def profile(self, sources: list[str | Path]) -> dict[str, Any]:
        """Run the registered deterministic profile Lens and detect source change."""
        resolved = [str(Path(source).expanduser().resolve()) for source in sources]
        bundle = self._bundle(resolved)
        fingerprint = bundle.catalog.source_fingerprint
        schema_hash = schema_digest(bundle)
        profile_id = stable_id("ontology-source-profile", self.dataset_id, fingerprint)
        head_key = _key(self.dataset_id, "head")
        fields = _schema_projection(bundle)
        files = [{"name": table.source_path.split("/")[-1], "sha256": table.source_sha256}
                 for table in bundle.catalog.tables]
        source_event = NativeEvent(
            event_id=profile_id, event_type="ontology.source.snapshot",
            event_time=datetime.now(timezone.utc), source="reflex.ontology_lifecycle",
            attributes={"dataset_id": self.dataset_id, "source_fingerprint": fingerprint,
                        "schema_digest": schema_hash, "table_count": len(bundle.catalog.tables)},
            payload={"schema": fields}, provenance={"files": files,
                "profile_policy": bundle.catalog.profile_policy},
            schema_ref=schema_hash,
            idempotency_key=f"ontology-profile:{self.dataset_id}:{fingerprint}")
        with closing(EventStore(self.ledger_path)) as ledger, closing(StateStore(self.state_path)) as state:
            # Keep the original timestamp when the same logical snapshot is retried.
            source_event = source_event.model_copy(update={
                "event_time": self._event_time(ledger, source_event.event_id)})
            prior = state.get("discovery", head_key)
            duplicate = bool(prior and prior.get("source_fingerprint") == fingerprint)
            ref = FunctionRef(function_id="reflex.ontology.deterministic-source-profile",
                              version="1", kind="lens")
            reaction = ReactionDefinition(reaction_id="reflex.ontology.profile-and-change-detection",
                version="1", subscriptions=("ontology.source.snapshot",),
                nodes=(ReactionNode(node_id="profile", function=ref,
                    accepts_event_types=("ontology.source.snapshot",)),))

            def profile_lens(event, snapshot):
                previous = snapshot.get(f"discovery:{head_key}") or prior
                if previous is None:
                    change = "first_seen"
                elif previous.get("source_fingerprint") == event.attributes["source_fingerprint"]:
                    change = "unchanged"
                elif previous.get("schema_digest") != event.attributes["schema_digest"]:
                    change = "schema_changed"
                else:
                    change = "data_changed"
                return [ObservationEvent(
                    event_id=stable_id("ontology-profile-finding", event.event_id),
                    event_type="ontology.source.profiled", event_time=event.event_time,
                    source="reflex.ontology_lifecycle", parent_event_ids=(event.event_id,),
                    causation_id=event.event_id, lens_id=ref.function_id,
                    lens_version=ref.version, subject=self.dataset_id,
                    payload={"dataset_id": self.dataset_id, "source_fingerprint": fingerprint,
                        "schema_digest": schema_hash, "change": change,
                        "material_change": change in {"first_seen", "schema_changed", "data_changed"},
                        "schema": fields},
                )]

            registry = FunctionRegistry()
            registry.register(ref, profile_lens,
                description="Deterministic schema and profile change detector",
                provider="reflex.ontology_lifecycle", provider_version="1")
            runtime = ReactionRuntime(ledger, state, registry)
            run = runtime.process(source_event, reaction)
            if run.status != "succeeded":
                raise RuntimeError("source profile Reaction failed: " + "; ".join(run.errors))
            findings = self._observations(ledger, run.emitted_event_ids)
            if len(findings) != 1:
                raise RuntimeError("source profile Reaction did not emit exactly one finding")
            observed = findings[0]
            change = "unchanged" if duplicate else observed.payload["change"]
            if not duplicate:
                state.set("discovery", head_key, {"dataset_id": self.dataset_id,
                    "source_fingerprint": fingerprint, "schema_digest": schema_hash,
                    "profile_event_id": source_event.event_id},
                    f"profile ontology source ({change})")
            profile = {"dataset_id": self.dataset_id, "source_paths": resolved,
                "sample_limit": self.sample_limit, "source_fingerprint": fingerprint,
                "schema_digest": schema_hash, "profile_event_id": source_event.event_id,
                "change": change, "duplicate": duplicate,
                "catalog": bundle.catalog.model_dump(mode="json")}
            write_json(self.workspace / "current-profile.json", profile)
            version_path = self.workspace / "profiles" / f"{fingerprint}.json"
            write_json(version_path, profile)
            active = state.get("discovery", _key(self.dataset_id, "active"))
            active_candidate = self._load_candidate(active["candidate_id"]) if active else None
            return {"status": change, "duplicate": duplicate,
                "profile_event_id": source_event.event_id,
                "source_fingerprint": fingerprint, "schema_digest": schema_hash,
                "table_count": len(bundle.catalog.tables),
                "relationship_hypothesis_count": len(bundle.catalog.relationship_hypotheses),
                "active_candidate_id": active.get("candidate_id") if active else None,
                "active_matches_current_source": bool(active_candidate
                    and active_candidate.get("source_fingerprint") == fingerprint
                    and active_candidate.get("schema_digest") == schema_hash),
                "authoring_required": change in {"first_seen", "schema_changed", "data_changed"},
                "runtime_llm_calls": 0, "external_actions": False}

    def _load_candidate(self, candidate_id: str) -> dict[str, Any]:
        path = self._candidate_path(candidate_id)
        if not path.is_file():
            raise FileNotFoundError(f"candidate {candidate_id} was not found")
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def _chat(provider: str, model: str | None, api_timeout: float):
        if provider == "openai":
            return OpenAIResponsesChat(model=model, max_calls=1, timeout=api_timeout)
        if provider == "codex":
            return CodexCliChat(model=model or "gpt-6-luna", max_calls=1, timeout=180)
        raise ValueError("provider must be 'codex' or 'openai'")

    def stage(self, *, goal: str, clarification: str = "", provider: str = "codex",
              model: str | None = None, api_timeout: float = 90, source_context: str = "",
              chat: Any | None = None) -> dict[str, Any]:
        """Run the gated authoring Reaction once and stage its typed proposal."""
        profile = self._current_profile()
        # Re-read local sources; authoring cannot reuse a profile from stale bytes.
        bundle = self._bundle(profile["source_paths"])
        if bundle.catalog.source_fingerprint != profile["source_fingerprint"]:
            self.profile(profile["source_paths"])
            raise OntologyProposalError("source changed since profile; inspect the new profile and restage")
        model_chat = chat or self._chat(provider, model, api_timeout)
        effective_model = getattr(model_chat, "model", None) or model or (
            "gpt-6-luna" if provider == "codex" else "provider-default")
        context_hash = sha256(source_context.encode("utf-8")).hexdigest()
        request_id = stable_id("ontology-authoring-request", self.dataset_id,
            profile["source_fingerprint"], goal, clarification, context_hash, provider, effective_model)
        event = NativeEvent(event_id=request_id, event_type="ontology.authoring.requested",
            event_time=datetime.now(timezone.utc), source="reflex.ontology_lifecycle",
            attributes={"dataset_id": self.dataset_id,
                "source_fingerprint": profile["source_fingerprint"],
                "schema_digest": profile["schema_digest"], "goal": goal,
                "clarification": clarification, "provider": provider,
                "source_context_sha256": context_hash,
                "model": effective_model},
            parent_event_ids=(profile["profile_event_id"],), schema_ref=profile["schema_digest"],
            idempotency_key=f"ontology-authoring:{request_id}")
        ref = FunctionRef(function_id="reflex.ontology.gated-semantic-authoring",
                          version="1", kind="skill")
        reaction = ReactionDefinition(reaction_id="reflex.ontology.explicit-authoring",
            version="1", subscriptions=("ontology.authoring.requested",),
            nodes=(ReactionNode(node_id="author-typed-proposal", function=ref,
                accepts_event_types=("ontology.authoring.requested",)),))

        def author(event, _state):
            try:
                proposal, metadata = author_proposal(bundle.catalog,
                    goal=event.attributes["goal"], clarification=event.attributes["clarification"],
                    source_context=source_context, model=model_chat)
                result = {"status": "proposal", "proposal": proposal.model_dump(mode="json"),
                          "provider_metadata": metadata}
            except Exception as error:
                metadata = getattr(error, "provider_metadata",
                    model_chat.provider_metadata() if hasattr(model_chat, "provider_metadata") else None)
                result = {"status": "rejected", "reason": str(error),
                          "provider_metadata": metadata, "candidate_staged": False}
            return [ObservationEvent(event_id=stable_id("ontology-authoring-result", event.event_id),
                event_type="ontology.authoring.result", event_time=event.event_time,
                source="reflex.ontology_lifecycle", parent_event_ids=(event.event_id,),
                causation_id=event.event_id, lens_id=ref.function_id, lens_version=ref.version,
                subject=event.event_id, payload=result)]

        registry = FunctionRegistry()
        registry.register(ref, author, description="One bounded, explicit semantic authoring request",
            deterministic=False, provider=provider, provider_version=model or "provider-default")
        with closing(EventStore(self.ledger_path)) as ledger, closing(StateStore(self.state_path)) as state:
            event = event.model_copy(update={"event_time": self._event_time(ledger, event.event_id)})
            duplicate = any(item.event_id == event.event_id for item in ledger.all_events())
            run = ReactionRuntime(ledger, state, registry).process(event, reaction)
            if run.status != "succeeded":
                raise RuntimeError("authoring Reaction failed: " + "; ".join(run.errors))
            findings = self._observations(ledger, run.emitted_event_ids)
            if len(findings) != 1:
                raise RuntimeError("authoring Reaction did not emit exactly one result")
            result = findings[0].payload
            if result.get("status") != "proposal":
                rejection = {"status": "rejected", "candidate_staged": False,
                    "reason": result.get("reason", "authoring was rejected"),
                    "provider_metadata": result.get("provider_metadata"),
                    "request_event_id": event.event_id}
                rejection_dir = self.workspace / "authoring-rejections"
                rejection_dir.mkdir(exist_ok=True)
                write_json(rejection_dir / f"{event.event_id}.json", rejection)
                return rejection
            proposal = OntologyProposal.model_validate(result["proposal"])
            candidate = candidate_record(bundle.catalog, proposal, result["provider_metadata"],
                goal=goal, source_paths=profile["source_paths"])
            version_hash = canonical_digest({"dataset_id": self.dataset_id,
                "source_fingerprint": profile["source_fingerprint"],
                "schema_digest": profile["schema_digest"],
                "ontology_sha256": candidate["ontology_sha256"], "goal": goal,
                "clarification": clarification, "source_context_sha256": context_hash,
                "provider_metadata": result["provider_metadata"]})
            candidate_id = "ontology-lifecycle-" + version_hash[:20]
            candidate.update({"candidate_id": candidate_id,
                "version": f"v1+source.sha256.{profile['source_fingerprint']}+schema.sha256.{profile['schema_digest']}+ontology.sha256.{candidate['ontology_sha256']}",
                "dataset_id": self.dataset_id, "source_fingerprint": profile["source_fingerprint"],
                "schema_digest": profile["schema_digest"], "profile_event_id": profile["profile_event_id"],
                "authoring_request_event_id": event.event_id,
                "authoring_result_event_id": findings[0].event_id,
                "authoring_clarification": clarification,
                "authoring_source_context_sha256": context_hash,
                "status": "staged", "replay": None, "approval_record": None,
                "safety": {"runtime_llm_calls": 0, "external_actions": False}})
            path = self._candidate_path(candidate_id)
            if not path.exists():
                write_json(path, candidate)
                state.set("discovery", _key(self.dataset_id, f"candidate:{candidate_id}"),
                    {"candidate_id": candidate_id, "status": "staged", "version": candidate["version"]},
                    "stage typed ontology proposal; approval still required")
            return {"status": "staged", "candidate_id": candidate_id,
                "version": candidate["version"], "duplicate_authoring_request": duplicate,
                "provider_metadata": candidate["provider_metadata"],
                "semantic_fields": sum(len(item["fields"]) for item in candidate["ontology"]["entities"]),
                "relationships": len(candidate["ontology"]["relationships"]),
                "derived_measures": len(candidate["ontology"].get("derived_measures", [])),
                "approval_required": True, "active": False}

    def _mark_candidate(self, candidate: dict[str, Any], status: str, reason: str) -> None:
        candidate["status"] = status
        candidate["status_updated_at"] = datetime.now(timezone.utc).isoformat()
        write_json(self._candidate_path(candidate["candidate_id"]), candidate)
        with closing(StateStore(self.state_path)) as state:
            state.set("discovery", _key(self.dataset_id, f"candidate:{candidate['candidate_id']}"),
                {"candidate_id": candidate["candidate_id"], "status": status,
                 "version": candidate["version"]}, reason)

    def replay(self, candidate_id: str) -> dict[str, Any]:
        """Validate and replay two deterministic Reactions that depend on ontology."""
        candidate = self._load_candidate(candidate_id)
        profile = self.profile(candidate["source_paths"])
        current_bundle = self._bundle(candidate["source_paths"])
        if (candidate["source_fingerprint"] != current_bundle.catalog.source_fingerprint
                or candidate["schema_digest"] != schema_digest(current_bundle)):
            if candidate["status"] in {"staged", "validated"}:
                self._mark_candidate(candidate, "stale", "source changed; ontology must be restaged")
            raise OntologyProposalError("candidate is stale for the current source; stage a fresh semantic version")
        if candidate["status"] not in {"staged", "validated", "approved"}:
            raise OntologyProposalError(f"candidate cannot be replayed from status {candidate['status']!r}")
        proposal = OntologyProposal.model_validate(candidate["ontology"])
        profile_event_id = profile["profile_event_id"]
        results: dict[str, Any] = {}
        with closing(EventStore(self.ledger_path)) as ledger, closing(StateStore(self.state_path)) as state:
            for kind in ("fields", "relationships"):
                request_type = f"ontology.validation.{kind}.requested"
                output_type = f"ontology.validation.{kind}.result"
                function_ref = FunctionRef(function_id=f"reflex.ontology.validate-{kind}",
                    version="1", kind="lens")
                reaction = ReactionDefinition(
                    reaction_id=f"reflex.ontology.dependent-{kind}-validation",
                    version=candidate["version"], subscriptions=(request_type,),
                    nodes=(ReactionNode(node_id=f"validate-{kind}", function=function_ref,
                        accepts_event_types=(request_type,)),))
                trigger_id = stable_id("ontology-validation-request", candidate_id, kind)
                trigger = NativeEvent(event_id=trigger_id, event_type=request_type,
                    event_time=self._event_time(ledger, trigger_id), source="reflex.ontology_lifecycle",
                    attributes={"dataset_id": self.dataset_id, "candidate_id": candidate_id,
                        "source_fingerprint": candidate["source_fingerprint"],
                        "schema_digest": candidate["schema_digest"], "kind": kind},
                    parent_event_ids=(profile_event_id,), schema_ref=candidate["schema_digest"],
                    idempotency_key=f"ontology-validation:{candidate_id}:{kind}")

                def validate_node(event, _state, check_kind=kind):
                    passed, details = self._validate_dependency(check_kind, proposal, current_bundle)
                    return [ObservationEvent(event_id=stable_id("ontology-validation-result", event.event_id),
                        event_type=output_type, event_time=event.event_time,
                        source="reflex.ontology_lifecycle", parent_event_ids=(event.event_id,),
                        causation_id=event.event_id, lens_id=function_ref.function_id,
                        lens_version=function_ref.version, subject=candidate_id,
                        payload={"candidate_id": candidate_id, "version": candidate["version"],
                            "source_fingerprint": candidate["source_fingerprint"],
                            "schema_digest": candidate["schema_digest"], "passed": passed,
                            "details": details})]

                registry = FunctionRegistry()
                registry.register(function_ref, validate_node,
                    description=f"Deterministic ontology-dependent {kind} validation",
                    provider="reflex.ontology_lifecycle", provider_version="1")
                run = ReactionRuntime(ledger, state, registry).process(trigger, reaction, replay=True)
                if run.status != "succeeded":
                    results[kind] = {"passed": False, "errors": list(run.errors), "run_id": run.run_id}
                    continue
                findings = self._observations(ledger, run.emitted_event_ids)
                if len(findings) != 1:
                    results[kind] = {"passed": False, "errors": ["validation Reaction emitted no unique result"]}
                else:
                    results[kind] = {**findings[0].payload, "run_id": run.run_id,
                                     "replayed": run.replay}
            passed = all(result.get("passed") is True for result in results.values()) and len(results) == 2
            candidate["replay"] = {"status": "passed" if passed else "failed",
                "source_fingerprint": current_bundle.catalog.source_fingerprint,
                "schema_digest": schema_digest(current_bundle),
                "reactions": results, "runtime_llm_calls": 0, "external_actions": False,
                "completed_at": datetime.now(timezone.utc).isoformat()}
            if passed and candidate["status"] == "staged":
                self._mark_candidate(candidate, "validated", "dependent Reactions replayed successfully")
                candidate["replay"] = {"status": "passed",
                    "source_fingerprint": current_bundle.catalog.source_fingerprint,
                    "schema_digest": schema_digest(current_bundle),
                    "reactions": results, "runtime_llm_calls": 0, "external_actions": False,
                    "completed_at": candidate["status_updated_at"]}
                write_json(self._candidate_path(candidate_id), candidate)
            else:
                write_json(self._candidate_path(candidate_id), candidate)
                if not passed and candidate["status"] == "staged":
                    self._mark_candidate(candidate, "validation_failed", "dependent Reaction replay failed")
            return {"status": candidate["replay"]["status"], "candidate_id": candidate_id,
                "version": candidate["version"], "dependent_reactions": results,
                "approval_required": True, "active": False,
                "runtime_llm_calls": 0, "external_actions": False}

    @staticmethod
    def _validate_dependency(kind: str, proposal: OntologyProposal, bundle: SourceBundle) -> tuple[bool, dict[str, Any]]:
        try:
            cardinalities = validate_proposal(proposal, bundle.catalog)
            if kind == "fields":
                mapped = sum(len(entity.fields) for entity in proposal.entities)
                measures = sum(len(measure.source_fields) for measure in proposal.derived_measures)
                return True, {"mapped_physical_fields": mapped,
                    "derived_measure_inputs": measures, "derived_measures": len(proposal.derived_measures),
                    "validation": "all entity/table/source-field references are current"}
            pairs = {hypothesis.hypothesis_id: hypothesis
                     for hypothesis in bundle.catalog.relationship_hypotheses}
            checked = []
            for relation in proposal.relationships:
                hypothesis = pairs[relation.hypothesis_id]
                pair_count = len(materialize_hypothesis(bundle, relation.hypothesis_id))
                checked.append({"relationship_id": relation.relationship_id,
                    "hypothesis_id": hypothesis.hypothesis_id,
                    "cardinality": cardinalities[relation.relationship_id],
                    "matched_source_values": hypothesis.matched_source_values,
                    "joined_rows": pair_count, "truth_status": "hypothesis; reviewer meaning remains unverified"})
            return True, {"validated_relationships": checked}
        except (OntologyProposalError, KeyError, ValueError) as error:
            return False, {"error": str(error)}

    def approve(self, candidate_id: str) -> dict[str, Any]:
        """Activate only a fresh candidate that passed both deterministic replays."""
        candidate = self._load_candidate(candidate_id)
        profile = self._current_profile()
        current_bundle = self._bundle(profile["source_paths"])
        if (candidate["source_fingerprint"] != current_bundle.catalog.source_fingerprint
                or candidate["schema_digest"] != schema_digest(current_bundle)):
            if candidate["status"] != "approved":
                self._mark_candidate(candidate, "stale", "approval blocked by source change")
            raise OntologyProposalError("approval denied: candidate is stale for current source/schema")
        if candidate.get("status") != "validated" or candidate.get("replay", {}).get("status") != "passed":
            raise PermissionError("approval requires successful dependent Reaction replay")
        candidate["status"] = "approved"
        candidate["approved_at"] = datetime.now(timezone.utc).isoformat()
        candidate["approval_record"] = "explicit ontology lifecycle approve command"
        candidate["approval_digest"] = canonical_digest({"version": candidate["version"],
            "ontology_sha256": candidate["ontology_sha256"],
            "source_fingerprint": candidate["source_fingerprint"],
            "schema_digest": candidate["schema_digest"]})
        candidate["active"] = True
        write_json(self._candidate_path(candidate_id), candidate)
        with closing(StateStore(self.state_path)) as state:
            state.set("discovery", _key(self.dataset_id, f"candidate:{candidate_id}"),
                {"candidate_id": candidate_id, "status": "approved", "version": candidate["version"],
                 "approval_digest": candidate["approval_digest"]}, "explicit human approval")
            state.set("discovery", _key(self.dataset_id, "active"),
                {"candidate_id": candidate_id, "version": candidate["version"],
                 "source_fingerprint": candidate["source_fingerprint"],
                 "schema_digest": candidate["schema_digest"]}, "explicitly activate approved ontology")
        return {"status": "approved", "candidate_id": candidate_id,
            "version": candidate["version"], "approval_digest": candidate["approval_digest"],
            "active": True, "runtime_llm_calls": 0, "external_actions": False}

    def status(self) -> dict[str, Any]:
        profile = self._current_profile()
        with closing(StateStore(self.state_path)) as state:
            active = state.get("discovery", _key(self.dataset_id, "active"))
            candidates = []
            for path in sorted((self.workspace / "candidates").glob("ontology-lifecycle-*.json")):
                candidate = json.loads(path.read_text(encoding="utf-8"))
                candidates.append({"candidate_id": candidate["candidate_id"],
                    "version": candidate["version"], "status": candidate["status"],
                    "matches_current_source": candidate["source_fingerprint"] == profile["source_fingerprint"],
                    "matches_current_schema": candidate["schema_digest"] == profile["schema_digest"],
                    "active": bool(active and active.get("candidate_id") == candidate["candidate_id"])})
            active_record = next((item for item in candidates if item["active"]), None)
            safe = bool(active_record and active_record["status"] == "approved"
                        and active_record["matches_current_source"] and active_record["matches_current_schema"])
            return {"dataset_id": self.dataset_id, "current_source_fingerprint": profile["source_fingerprint"],
                "current_schema_digest": profile["schema_digest"], "active_candidate": active_record,
                "safe_for_current_source": safe, "candidates": candidates,
                "normal_runtime_llm_calls": 0, "external_actions": False}


def run_evolution_demo(workspace: str | Path) -> dict[str, Any]:
    """Exercise source evolution using a deterministic authoring test double."""
    from tempfile import TemporaryDirectory

    root = Path(workspace).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    run_root = root / f"run-{uuid4().hex[:12]}"
    run_root.mkdir()
    source = run_root / "source"
    source.mkdir(exist_ok=True)
    accounts = source / "accounts.csv"
    orders = source / "orders.csv"

    class DemoChat:
        def __init__(self, include_channel: bool):
            self.include_channel = include_channel
            self.calls = 0

        def reply(self, messages):
            self.calls += 1
            relationship_id = "rel:orders.account_id->accounts.account_id"
            order_fields = {
                "id": {"source_field": "order_id", "meaning": "Order identity", "evidence": "physical source field"},
                "account_key": {"source_field": "account_id", "meaning": "Account reference", "evidence": "physical source field"},
                "amount": {"source_field": "amount", "meaning": "Recorded amount", "evidence": "physical source field"},
            }
            if self.include_channel:
                order_fields["channel"] = {"source_field": "channel", "meaning": "Recorded order channel", "evidence": "physical source field"}
            return json.dumps({"ontology_id": "orders-and-accounts", "ontology_version": "1",
                "entities": [
                    {"entity_id": "account", "label": "Account", "source_table": "accounts",
                     "table_evidence": "Account file and fields.", "fields": {
                        "id": {"source_field": "account_id", "meaning": "Account identity", "evidence": "physical source field"},
                        "risk_tier": {"source_field": "risk_tier", "meaning": "Recorded tier", "evidence": "physical source field"}}},
                    {"entity_id": "order", "label": "Order", "source_table": "orders",
                     "table_evidence": "Order file and fields.", "fields": order_fields}],
                "derived_measures": [], "relationships": [{"relationship_id": "order-account",
                    "from_entity": "order", "from_semantic_field": "account_key",
                    "to_entity": "account", "to_semantic_field": "id",
                    "hypothesis_id": relationship_id,
                    "meaning": "Sample values overlap as an account reference.",
                    "evidence": "Measured value overlap; semantic meaning remains a hypothesis."}],
                "open_questions": []})

        def provider_metadata(self):
            return {"provider": "deterministic-demo-test-double", "model": None,
                    "calls_used": self.calls, "calls_succeeded": self.calls,
                    "total_tokens": None}

    _write_evolution_sources(accounts, orders, version=1)
    lifecycle = OntologyLifecycle(run_root / "lifecycle", "orders-demo", sample_limit=5000)
    initial = lifecycle.profile([accounts, orders])
    first_chat = DemoChat(include_channel=False)
    first_stage = lifecycle.stage(goal="Map orders and accounts for review.",
        provider="codex", chat=first_chat)
    duplicate_authoring = lifecycle.stage(goal="Map orders and accounts for review.",
        provider="codex", chat=first_chat)
    first_replay = lifecycle.replay(first_stage["candidate_id"])
    first_approval = lifecycle.approve(first_stage["candidate_id"])
    _write_evolution_sources(accounts, orders, version=2)
    evolved = lifecycle.profile([accounts, orders])
    after_evolution = lifecycle.status()
    try:
        lifecycle.replay(first_stage["candidate_id"])
        stale_rejected = False
    except OntologyProposalError:
        stale_rejected = True
    second_stage = lifecycle.stage(goal="Map orders and accounts for review.",
        clarification="The source added channel as a physical order field.", provider="codex",
        chat=DemoChat(include_channel=True))
    second_replay = lifecycle.replay(second_stage["candidate_id"])
    preapproval = lifecycle.status()
    second_candidate_view = next(item for item in preapproval["candidates"]
                                 if item["candidate_id"] == second_stage["candidate_id"])
    second_approval = lifecycle.approve(second_stage["candidate_id"])
    duplicate = lifecycle.profile([accounts, orders])
    final_status = lifecycle.status()
    with closing(EventStore(lifecycle.ledger_path)) as ledger:
        event_counts: dict[str, int] = {}
        for item in ledger.all_events():
            event_counts[item.event_type] = event_counts.get(item.event_type, 0) + 1
    return {"workspace": str(run_root),
        "authoring_provider": "deterministic-demo-test-double; CLI default is Codex Luna",
        "initial_profile": initial, "first_candidate": first_stage,
        "duplicate_authoring_request": duplicate_authoring,
        "first_dependent_replay": first_replay, "first_approval": first_approval,
        "schema_evolution": evolved, "prior_version_after_change": after_evolution,
        "stale_candidate_replay_rejected": stale_rejected,
        "second_candidate": second_stage, "second_dependent_replay": second_replay,
        "second_candidate_before_approval": {**second_candidate_view,
            "safe_for_current_source_before_activation": preapproval["safe_for_current_source"]},
        "second_approval": second_approval, "identical_retry": duplicate,
        "final_status": final_status, "ledger_event_counts": event_counts,
        "external_actions": False}


def _write_evolution_sources(accounts: Path, orders: Path, *, version: int) -> None:
    accounts.write_text("account_id,risk_tier\nA1,standard\nA2,high\nA3,standard\n", encoding="utf-8")
    if version == 1:
        orders.write_text("order_id,account_id,amount\nO1,A1,40\nO2,A2,70\nO3,A1,55\n", encoding="utf-8")
    else:
        orders.write_text("order_id,account_id,amount,channel\nO1,A1,40,web\nO2,A2,70,store\nO3,A1,55,web\n", encoding="utf-8")


__all__ = ["OntologyLifecycle", "run_evolution_demo", "schema_digest"]
