"""CLI for source profiling, Luna ontology review, and deterministic replay."""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import statistics
import sys
from typing import Any

from pydantic import ValidationError

from reflex.chat_providers import CodexCliChat, OpenAIResponsesChat
from reflex.contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from reflex.core.models.events import NativeEvent, ObservationEvent, stable_id
from reflex.core.storage import EventStore, StateStore
from reflex.ontology_discovery import (OntologyEntityMap, OntologyProposal, OntologyProposalError,
    assert_candidate_fresh, author_proposal, candidate_record, canonical_digest, write_json)
from reflex.ontology_sources import SourceBundle, materialize_hypothesis, profile_sources
from reflex.registry import FunctionRegistry
from reflex.runtime import ReactionRuntime


def _proposal(candidate: dict[str, Any]) -> OntologyProposal:
    try:
        proposal = OntologyProposal.model_validate(candidate["ontology"])
    except (KeyError, ValidationError) as error:
        raise OntologyProposalError("candidate contains no valid typed ontology") from error
    return proposal


def _entity_map(proposal: OntologyProposal) -> dict[str, OntologyEntityMap]:
    return {entity.entity_id: entity for entity in proposal.entities}


def _resolve_event_semantics(bundle: SourceBundle, proposal: OntologyProposal, *,
                             requested_entity: str, requested_signal: str,
                             requested_time: str, requested_id: str) -> tuple[str, str, str, str]:
    entities = _entity_map(proposal)
    entity = entities.get(requested_entity)
    if entity is None:
        exact = [item for item in proposal.entities if item.source_table.casefold() == requested_entity.casefold()]
        if not exact:
            singular = requested_entity.casefold().removesuffix("s")
            exact = [item for item in proposal.entities if item.entity_id.casefold().removesuffix("s") == singular
                     or item.source_table.casefold().removesuffix("s") == singular]
        if len(exact) != 1:
            raise OntologyProposalError(f"cannot resolve scoring entity {requested_entity!r}; choose a mapped entity or source table")
        entity = exact[0]
    source_table = next(item for item in bundle.catalog.tables if item.name == entity.source_table)
    profile_fields = {item.name: item for item in source_table.fields}

    def resolve(requested: str, matches, label: str) -> str:
        if requested not in {"", "auto"} and requested in entity.fields:
            return requested
        candidates = [semantic for semantic, mapping in entity.fields.items() if matches(profile_fields[mapping.source_field])]
        if len(candidates) != 1:
            raise OntologyProposalError(f"cannot infer one {label} semantic field from the source profile; pass it explicitly")
        return candidates[0]

    signal_semantic = resolve(requested_signal,
        lambda field: field.inferred_type in {"integer", "number"} and field.unit_hint is not None, "unit-bearing numeric signal")
    if requested_signal not in {"", "auto"} and requested_signal not in entity.fields:
        numeric = [semantic for semantic, mapping in entity.fields.items()
                   if profile_fields[mapping.source_field].inferred_type in {"integer", "number"}]
        if len(numeric) == 1:
            signal_semantic = numeric[0]
        else:
            raise OntologyProposalError(f"semantic field {requested_signal!r} is not mapped; choose one of {numeric}")
    time_semantic = resolve(requested_time,
        lambda field: field.inferred_type == "datetime" and field.timestamp_parse_count > 0, "timestamp")
    id_semantic = resolve(requested_id,
        lambda field: field.primary_key_candidate and field.inferred_type != "datetime", "unique identity")
    return entity.entity_id, signal_semantic, time_semantic, id_semantic


def _parse_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise OntologyProposalError(f"selected event-time field is not an ISO datetime: {value!r}") from error
    else:
        raise OntologyProposalError("selected event-time field must contain an ISO timestamp")
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def _build_event_rows(bundle: SourceBundle, proposal: OntologyProposal, *, relationship_id: str,
                      signal_entity: str, signal_semantic: str, time_semantic: str,
                      id_semantic: str) -> list[tuple[NativeEvent, dict[str, Any]]]:
    entities = _entity_map(proposal)
    if signal_entity not in entities:
        raise OntologyProposalError(f"unknown scoring entity {signal_entity!r}")
    signal_map = entities[signal_entity]
    for semantic in (signal_semantic, time_semantic, id_semantic):
        if semantic not in signal_map.fields:
            raise OntologyProposalError(f"scoring entity {signal_entity!r} has no semantic field {semantic!r}")
    signal_profile = next(item for item in bundle.catalog.tables if item.name == signal_map.source_table)
    fields = {field.name: field for field in signal_profile.fields}
    signal_field = signal_map.fields[signal_semantic].source_field
    time_field = signal_map.fields[time_semantic].source_field
    id_field = signal_map.fields[id_semantic].source_field
    if fields[signal_field].inferred_type not in {"integer", "number"}:
        raise OntologyProposalError("the selected review signal must be numeric")
    if fields[time_field].inferred_type != "datetime":
        raise OntologyProposalError("the selected time field lacks ISO timestamp evidence")

    link = next((item for item in proposal.relationships if item.relationship_id == relationship_id), None)
    if link is None:
        raise OntologyProposalError(f"unknown ontology relationship {relationship_id!r}")
    cardinalities = bundle.catalog.relationship_hypotheses
    hypothesis = next((item for item in cardinalities if item.hypothesis_id == link.hypothesis_id), None)
    if hypothesis is None:
        raise OntologyProposalError("approved ontology relationship has no current profile hypothesis")
    pairs = materialize_hypothesis(bundle, hypothesis.hypothesis_id)
    entities_by_id = _entity_map(proposal)
    from_entity, to_entity = entities_by_id[link.from_entity], entities_by_id[link.to_entity]
    if signal_entity == link.from_entity:
        signal_is_from = True
    elif signal_entity == link.to_entity:
        signal_is_from = False
    else:
        raise OntologyProposalError("scoring entity is not part of the selected relationship")
    rows: list[tuple[NativeEvent, dict[str, Any]]] = []
    unique_ids: set[str] = set()
    for from_row, to_row in pairs:
        signal_row = from_row if signal_is_from else to_row
        context_row = to_row if signal_is_from else from_row
        raw_signal = signal_row.get(signal_field)
        try:
            signal = float(raw_signal)
        except (ValueError, TypeError, OverflowError) as error:
            raise OntologyProposalError(f"numeric signal value is invalid: {raw_signal!r}") from error
        if signal != signal or signal in (float("inf"), float("-inf")):
            raise OntologyProposalError("numeric signal contains a non-finite value")
        event_time = _parse_time(signal_row.get(time_field))
        source_id = str(signal_row.get(id_field, ""))
        if not source_id or source_id in unique_ids:
            raise OntologyProposalError("selected source identity field is missing or duplicated")
        unique_ids.add(source_id)
        other_entity = to_entity if signal_is_from else from_entity
        attrs: dict[str, Any] = {"signal": signal, "signal_semantic": signal_semantic,
            "signal_entity": signal_entity, "signal_source_table": signal_map.source_table,
            "source_record_id": source_id, "event_time": event_time.isoformat()}
        for semantic, mapping in other_entity.fields.items():
            attrs[f"context.{other_entity.entity_id}.{semantic}"] = context_row.get(mapping.source_field)
        provenance = {"source_fingerprint": bundle.catalog.source_fingerprint,
            "source_hypothesis_id": hypothesis.hypothesis_id,
            "relationship_truth_status": "sample_overlap_hypothesis; semantic meaning approved by reviewer",
            "from_source_record": str(from_row.get(from_entity.fields.get("id", next(iter(from_entity.fields.values()))).source_field, "")),
            "to_source_record": str(to_row.get(to_entity.fields.get("id", next(iter(to_entity.fields.values()))).source_field, ""))}
        event = NativeEvent(event_id=stable_id("ontology-discovery", bundle.catalog.source_fingerprint, source_id),
            event_type="ontology.review.signal", event_time=event_time,
            entity_ids=(source_id,), attributes=attrs, source="reflex.ontology_sources",
            provenance=provenance, relationships=(hypothesis.hypothesis_id,))
        rows.append((event, {"from_row": from_row, "to_row": to_row,
                             "hypothesis_id": hypothesis.hypothesis_id,
                             "source_record_id": source_id}))
    rows.sort(key=lambda item: (item[0].event_time, item[0].event_id))
    return rows


def _fit_signal(training: list[tuple[NativeEvent, dict[str, Any]]], multiplier: float) -> dict[str, Any]:
    values = [float(event.attributes["signal"]) for event, _ in training]
    center = statistics.median(values)
    mad = statistics.median(abs(value - center) for value in values)
    scale = 1.4826 * mad
    if scale == 0:
        scale = (max(values) - min(values)) / 1.349 if len(set(values)) > 1 else 1.0
    return {"center": round(center, 8), "mad": round(mad, 8), "scale": round(scale, 8),
            "multiplier": multiplier, "threshold": round(center + multiplier * scale, 8),
            "fit_count": len(values), "method": "median + multiplier × 1.4826 × MAD",
            "fit_labels_used": False}


def _reaction(policy: dict[str, Any], proposal_hash: str):
    ref = FunctionRef(function_id="reflex.ontology-discovery.review-signal", version="1", kind="lens")
    version = f"v1+ontology.sha256.{proposal_hash}+policy.sha256.{canonical_digest(policy)}"
    definition = ReactionDefinition(reaction_id="reflex.ontology-discovery.source-agnostic-review",
        version=version, subscriptions=("ontology.review.signal",),
        nodes=(ReactionNode(node_id="review-signal", function=ref,
                            accepts_event_types=("ontology.review.signal",)),))

    def lens(event: NativeEvent, _state: dict[str, Any]):
        score = float(event.attributes["signal"])
        review = score >= float(policy["threshold"])
        return [ObservationEvent(event_id=stable_id("ontology-review", version, event.event_id),
            event_type="observation.ontology_review", event_time=event.event_time,
            entity_ids=event.entity_ids, source="reflex.ontology_cli", parent_event_ids=(event.event_id,),
            causation_id=event.event_id, lens_id=ref.function_id, lens_version=ref.version,
            subject=event.event_id, payload={"review": review, "observed": score,
                "threshold": policy["threshold"], "reason": "training-derived robust upper-tail threshold",
                "action": "review" if review else "record", "external_action_enabled": False})]

    registry = FunctionRegistry()
    registry.register(ref, lens, description="Deterministic, training-derived review signal",
                      provider="reflex.ontology_cli", provider_version="1")
    registry.bind(definition)
    return definition, registry


def _current_bundle(candidate: dict[str, Any]) -> SourceBundle:
    sources = candidate.get("source_paths", [])
    if not sources:
        raise OntologyProposalError("candidate has no source file paths")
    bundle = profile_sources(sources, sample_limit=int(candidate.get("sample_limit", 5000)))
    assert_candidate_fresh(candidate, bundle.catalog)
    return bundle


def _authoring_chat(args: argparse.Namespace) -> Any:
    if args.provider == "openai":
        return OpenAIResponsesChat(model=args.model, max_calls=1, timeout=args.api_timeout)
    return CodexCliChat(model=args.model or "gpt-6-luna", max_calls=1, timeout=180)


def interpret(args: argparse.Namespace, *, model: Any | None = None) -> dict[str, Any]:
    """Stage a schema-only semantic proposal without forcing a detector or join."""
    bundle = profile_sources(args.source, sample_limit=args.sample_limit)
    output = Path(args.workspace).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    chat = model or _authoring_chat(args)
    context = args.source_context or ""
    if args.source_context_file:
        if context:
            raise ValueError("use either --source-context or --source-context-file")
        context = Path(args.source_context_file).expanduser().read_text(encoding="utf-8")
    focus_fields = list(args.focus_field or ())
    if args.focus_fields_file:
        focus_fields.extend(line.strip() for line in Path(args.focus_fields_file).expanduser()
            .read_text(encoding="utf-8").splitlines() if line.strip() and not line.lstrip().startswith("#"))
    focus_fields = list(dict.fromkeys(focus_fields))
    try:
        proposal, provider = author_proposal(bundle.catalog, goal=args.goal,
            clarification=args.clarification or "", source_context=context,
            focus_fields=tuple(focus_fields), model=chat)
    except Exception as error:
        rejection = {"status": "rejected", "reason": str(error),
            "provider_metadata": getattr(error, "provider_metadata",
                chat.provider_metadata() if hasattr(chat, "provider_metadata") else None),
            "candidate_staged": False, "approval_allowed": False}
        write_json(output / "interpretation-rejection.json", rejection)
        raise
    candidate = candidate_record(bundle.catalog, proposal, provider, goal=args.goal,
                                 source_paths=args.source)
    candidate.update({"status": "awaiting_semantic_review", "interpretation_only": True,
        "source_documentation_context": context,
        "authoring_focus_fields": focus_fields,
        "runtime_model_calls": 0, "external_actions": False})
    write_json(output / "source-profile.json", bundle.catalog.model_dump(mode="json"))
    write_json(output / "ontology-proposal.json", proposal.model_dump(mode="json"))
    write_json(output / "interpretation-candidate.json", candidate)
    return {"status": candidate["status"], "candidate_id": candidate["candidate_id"],
        "version": candidate["version"], "tables": [{"name": table.name,
            "source_format": table.source_format, "sampled_rows": table.sampled_rows,
            "fields": len(table.fields), "primary_key_candidates": list(table.primary_key_candidates),
            "timestamp_fields": [field.name for field in table.fields if field.timestamp_parse_count],
            "unit_evidence_fields": [field.name for field in table.fields if field.unit_hint]}
            for table in bundle.catalog.tables],
        "relationship_hypotheses": [item.model_dump(mode="json")
            for item in bundle.catalog.relationship_hypotheses],
        "semantic_proposal": proposal.model_dump(mode="json"),
        "provider_metadata": provider, "runtime_model_calls": 0, "external_actions": False,
        "artifacts": {"source_profile": str(output / "source-profile.json"),
            "proposal": str(output / "ontology-proposal.json"),
            "review_candidate": str(output / "interpretation-candidate.json")},
        "next": "review the interpretation candidate; no join, detector, or Reaction has been approved"}


def _load_gold(path: str | None) -> OntologyProposal | None:
    return OntologyProposal.model_validate_json(Path(path).read_text()) if path else None


def _projection(proposal: OntologyProposal, derived: dict[str, str]) -> dict[str, Any]:
    return {"entities": {entity.entity_id: {"source_table": entity.source_table,
                "fields": {semantic: mapping.source_field for semantic, mapping in entity.fields.items()}}
                for entity in proposal.entities},
            "relationships": [{"from_entity": link.from_entity,
                "from_semantic_field": link.from_semantic_field, "to_entity": link.to_entity,
                "to_semantic_field": link.to_semantic_field,
                "hypothesis_id": link.hypothesis_id,
                "source_derived_cardinality": derived.get(link.relationship_id)}
                for link in proposal.relationships]}


def _source_mapping(proposal: OntologyProposal) -> dict[str, dict[str, str]]:
    """Compare concrete source references, independent of authored label names."""
    return {entity.source_table: {mapping.source_field: mapping.source_field
            for mapping in entity.fields.values()} for entity in proposal.entities}


def _mapping_comparison(candidate: OntologyProposal, reference: OntologyProposal) -> dict[str, Any]:
    candidate_map, reference_map = _source_mapping(candidate), _source_mapping(reference)
    candidate_pairs = {(table, source_field) for table, fields in candidate_map.items()
                       for source_field in fields}
    reference_pairs = {(table, source_field) for table, fields in reference_map.items()
                       for source_field in fields}
    matched = candidate_pairs & reference_pairs
    return {"exact": candidate_map == reference_map,
        "candidate_source_fields": len(candidate_pairs), "reference_source_fields": len(reference_pairs),
        "matched_source_fields": len(matched),
        "candidate_only": sorted([list(item) for item in candidate_pairs - reference_pairs]),
        "reference_only": sorted([list(item) for item in reference_pairs - candidate_pairs]),
        "precision": round(len(matched) / len(candidate_pairs), 4) if candidate_pairs else 0.0,
        "recall": round(len(matched) / len(reference_pairs), 4) if reference_pairs else 0.0}


def _source_relationships(proposal: OntologyProposal, derived: dict[str, str]) -> list[tuple[str, str, str, str, str]]:
    entities = _entity_map(proposal)
    return sorted((entities[link.from_entity].source_table,
        entities[link.from_entity].fields[link.from_semantic_field].source_field,
        entities[link.to_entity].source_table,
        entities[link.to_entity].fields[link.to_semantic_field].source_field,
        derived.get(link.relationship_id, "unknown")) for link in proposal.relationships)


def prepare(args: argparse.Namespace, *, model: Any | None = None) -> dict[str, Any]:
    bundle = profile_sources(args.source, sample_limit=args.sample_limit)
    output = Path(args.workspace).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    goal = args.goal
    proposal_file = Path(args.proposal_file).expanduser().resolve() if args.proposal_file else None
    resolved_clarification = args.clarification or ""
    if proposal_file:
        saved = json.loads(proposal_file.read_text())
        if saved.get("source_fingerprint") != bundle.catalog.source_fingerprint:
            raise OntologyProposalError("saved proposal belongs to a different source profile")
        if saved.get("goal") != goal:
            raise OntologyProposalError("saved proposal was authored for a different business goal")
        resolved_clarification = saved.get("clarification", "")
        proposal = OntologyProposal.model_validate(saved["proposal"])
        derived = __import__("reflex.ontology_discovery", fromlist=["validate_proposal"]).validate_proposal
        derived(proposal, bundle.catalog)
        provider = saved.get("provider_metadata", {"provider": "saved-proposal", "calls_used": 0})
    else:
        chat = model or _authoring_chat(args)
        try:
            proposal, provider = author_proposal(bundle.catalog, goal=goal,
                clarification=args.clarification or "", model=chat)
        except Exception as error:
            rejection = {"status": "rejected", "reason": str(error),
                "provider_metadata": getattr(error, "provider_metadata",
                    chat.provider_metadata() if hasattr(chat, "provider_metadata") else None),
                "candidate_staged": False, "approval_allowed": False}
            write_json(output / "authoring-rejection.json", rejection)
            raise
        write_json(output / "ontology-proposal.json", {"source_fingerprint": bundle.catalog.source_fingerprint,
            "goal": goal, "clarification": resolved_clarification,
            "proposal": proposal.model_dump(mode="json"), "provider_metadata": provider})
    candidate = candidate_record(bundle.catalog, proposal, provider, goal=goal, source_paths=args.source)
    candidate["authoring_clarification"] = resolved_clarification
    candidate["sample_limit"] = args.sample_limit
    signal_entity, signal_semantic, time_semantic, id_semantic = _resolve_event_semantics(bundle, proposal,
        requested_entity=args.signal_entity, requested_signal=args.signal_semantic,
        requested_time=args.time_semantic, requested_id=args.id_semantic)
    candidate["scoring_profile"] = {"entity": signal_entity, "signal_semantic": signal_semantic,
        "time_semantic": time_semantic, "id_semantic": id_semantic,
        "relationship_id": args.relationship_id, "training_fraction": .75,
        "threshold_multiplier": args.multiplier,
        "authoring_clarification": args.clarification or ""}
    relationship_id = args.relationship_id
    if not relationship_id:
        if len(proposal.relationships) != 1:
            raise OntologyProposalError("select --relationship-id when the ontology contains zero or multiple joins")
        relationship_id = proposal.relationships[0].relationship_id
    candidate["scoring_profile"]["relationship_id"] = relationship_id
    selected_relationship = next(item for item in proposal.relationships if item.relationship_id == relationship_id)
    joined = _build_event_rows(bundle, proposal, relationship_id=relationship_id,
        signal_entity=signal_entity, signal_semantic=signal_semantic,
        time_semantic=time_semantic, id_semantic=id_semantic)
    if len(joined) < 12:
        raise OntologyProposalError("at least 12 joined observations are required for a useful time split")
    split = max(10, int(len(joined) * .75))
    if len(joined) - split < 2:
        split = len(joined) - 2
    training, holdout = joined[:split], joined[split:]
    if len(training) < 10:
        raise OntologyProposalError("at least 10 chronological training observations are required")
    policy = _fit_signal(training, args.multiplier)
    candidate["split"] = {"training": len(training), "holdout": len(holdout),
                           "ordering": "event_time ascending; tie broken by stable event id"}
    candidate["policy"] = policy
    candidate["training_replay"] = {"events": len(training), "review_flags": sum(
        event.attributes["signal"] >= policy["threshold"] for event, _ in training),
        "labels_used": False}
    holdout_flags = [{"source_record_id": meta["source_record_id"],
                      "event_id": event.event_id, "observed": event.attributes["signal"],
                      "review": event.attributes["signal"] >= policy["threshold"]}
                     for event, meta in holdout]
    candidate["holdout_preview"] = {"rows": len(holdout), "review_flags": sum(x["review"] for x in holdout_flags),
                                    "predictions": holdout_flags, "labels_used": False}
    gold = _load_gold(args.reference)
    if gold is not None:
        try:
            from reflex.ontology_discovery import validate_proposal
            gold_derived = validate_proposal(gold, bundle.catalog)
            gold_relationship = next((item for item in gold.relationships
                                      if item.hypothesis_id == selected_relationship.hypothesis_id), None)
            if gold_relationship is None:
                raise OntologyProposalError("independent reference has no matching relationship hypothesis")
            gold_entity, gold_signal_semantic, gold_time_semantic, gold_id_semantic = _resolve_event_semantics(bundle, gold,
                requested_entity=signal_entity, requested_signal=signal_semantic,
                requested_time=time_semantic, requested_id=id_semantic)
            gold_rows = _build_event_rows(bundle, gold, relationship_id=gold_relationship.relationship_id,
                signal_entity=gold_entity, signal_semantic=gold_signal_semantic,
                time_semantic=gold_time_semantic, id_semantic=gold_id_semantic)
            gold_policy = _fit_signal(gold_rows[:split], args.multiplier)
            gold_holdout = gold_rows[split:]
            gold_flags = [(meta["source_record_id"], event.attributes["signal"] >= gold_policy["threshold"])
                          for event, meta in gold_holdout]
            actual_flags = [(meta["source_record_id"], event.attributes["signal"] >= policy["threshold"])
                            for event, meta in holdout]
            candidate["independent_reference_comparison"] = {
                "provided_after_authoring": True,
                "source_field_mapping": _mapping_comparison(proposal, gold),
                "semantic_field_and_table_mapping_exact": _source_mapping(proposal) == _source_mapping(gold),
                "relationship_and_cardinality_exact": _source_relationships(proposal, candidate["source_derived_cardinalities"])
                    == _source_relationships(gold, gold_derived),
                "joined_source_record_ids_exact": [m["source_record_id"] for _, m in joined]
                    == [m["source_record_id"] for _, m in gold_rows],
                "holdout_reaction_decisions_exact": actual_flags == gold_flags,
                "candidate_holdout_flags": sum(value for _key, value in actual_flags),
                "reference_holdout_flags": sum(value for _key, value in gold_flags),
                "decision_differences": [{"source_record_id": left[0], "candidate": left[1], "reference": right[1]}
                    for left, right in zip(actual_flags, gold_flags) if left != right],
                "evaluator_labels_used_for_authoring": False,
            }
        except OntologyProposalError as error:
            candidate["independent_reference_comparison"] = {"error": str(error),
                "evaluator_labels_used_for_authoring": False}
    candidate["reaction_version"] = _reaction(policy, candidate["ontology_sha256"])[0].version
    write_json(output / "candidate.json", candidate)
    write_json(output / "prepare-report.json", candidate)
    write_json(output / "source-profile.json", bundle.catalog.model_dump(mode="json"))
    return {"status": candidate["status"], "candidate_id": candidate["candidate_id"],
            "version": candidate["version"], "source_fingerprint": candidate["source_fingerprint"],
            "table_count": len(bundle.catalog.tables), "relationship_hypothesis_count": len(bundle.catalog.relationship_hypotheses),
            "provider_metadata": provider, "mapping": _projection(proposal, candidate["source_derived_cardinalities"]),
            "comparison": candidate.get("independent_reference_comparison"),
            "training": candidate["training_replay"], "holdout_preview": candidate["holdout_preview"],
            "next": "inspect the staged mapping and replay, then explicitly run ontology approve"}


def approve(workspace: str | Path) -> dict[str, Any]:
    output = Path(workspace).expanduser().resolve()
    path = output / "candidate.json"
    if not path.is_file():
        raise FileNotFoundError(f"no candidate at {path}; run prepare first")
    candidate = json.loads(path.read_text())
    bundle = _current_bundle(candidate)
    proposal = _proposal(candidate)
    from reflex.ontology_discovery import validate_proposal
    validate_proposal(proposal, bundle.catalog)
    if candidate.get("status") != "staged":
        raise OntologyProposalError(f"candidate must be staged; found {candidate.get('status')!r}")
    candidate["status"] = "approved"
    candidate["approved_at"] = datetime.now(timezone.utc).isoformat()
    candidate["approval_record"] = "explicit ontology approve command"
    candidate["approval_digest"] = canonical_digest({"version": candidate["version"],
                                                       "ontology_sha256": candidate["ontology_sha256"]})
    write_json(path, candidate)
    return {"status": candidate["status"], "candidate_id": candidate["candidate_id"],
            "version": candidate["version"], "approved_at": candidate["approved_at"],
            "approval_digest": candidate["approval_digest"], "external_actions": False}


def score(workspace: str | Path) -> dict[str, Any]:
    output = Path(workspace).expanduser().resolve()
    path = output / "candidate.json"
    if not path.is_file():
        raise FileNotFoundError(f"no candidate at {path}; run prepare first")
    candidate = json.loads(path.read_text())
    if candidate.get("status") != "approved" or not candidate.get("approval_record"):
        raise PermissionError("holdout scoring requires an explicitly approved ontology")
    bundle = _current_bundle(candidate)
    proposal = _proposal(candidate)
    validate = __import__("reflex.ontology_discovery", fromlist=["validate_proposal"]).validate_proposal
    validate(proposal, bundle.catalog)
    profile = candidate["scoring_profile"]
    joined = _build_event_rows(bundle, proposal,
        relationship_id=profile["relationship_id"], signal_entity=profile["entity"],
        signal_semantic=profile["signal_semantic"], time_semantic=profile["time_semantic"],
        id_semantic=profile["id_semantic"])
    training_count = int(candidate["split"]["training"])
    holdout = joined[training_count:]
    reaction, registry = _reaction(candidate["policy"], candidate["ontology_sha256"])
    if reaction.version != candidate["reaction_version"]:
        raise OntologyProposalError("Reaction digest changed after approval; stage and approve a new version")
    store = EventStore(output / "evidence.duckdb")
    state = StateStore(output / "runtime-state.sqlite")
    runtime = ReactionRuntime(store, state, registry)
    results = []
    try:
        for event, source_row in holdout:
            run = runtime.process(event, reaction)
            observations = [item for item in store.all_events()
                if item.event_kind == "observation" and item.parent_event_ids == (event.event_id,)]
            finding = observations[-1] if observations else None
            if run.status != "succeeded" or finding is None:
                raise RuntimeError(f"Reaction failed for {source_row['source_record_id']}: {run.errors}")
            results.append({"source_record_id": source_row["source_record_id"], "event_id": event.event_id,
                "observed": finding.payload["observed"], "threshold": finding.payload["threshold"],
                "review": finding.payload["review"], "reason": finding.payload["reason"],
                "observation_id": finding.event_id, "reaction_run_id": run.run_id,
                "source_hypothesis_id": source_row["hypothesis_id"]})
    finally:
        store.close()
        state.close()
    result = {"status": "scored", "candidate_id": candidate["candidate_id"],
        "approved_version": candidate["version"], "reaction_version": reaction.version,
        "holdout_events_scored": len(results), "review_flags": sum(item["review"] for item in results),
        "results": results, "evidence_ledger": str(output / "evidence.duckdb"),
        "runtime_llm_calls": 0, "external_actions": False,
        "limitation": "A sample-overlap join and synthetic holdout demonstrate review lineage, not semantic truth or detection accuracy."}
    write_json(output / "score-report.json", result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="reflex ontology", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    profile = sub.add_parser("profile", help="profile local CSV, JSON/JSONL, or SQLite sources")
    profile.add_argument("--source", action="append", required=True)
    profile.add_argument("--sample-limit", type=int, default=5000)
    prep = sub.add_parser("prepare", help="ask Luna for a typed ontology candidate and stage a replay")
    prep.add_argument("--source", action="append", required=True, help="local source file; repeat for related tables")
    prep.add_argument("--goal", required=True)
    prep.add_argument("--workspace", required=True)
    prep.add_argument("--reference", help="independent manual ontology loaded only after Luna authors")
    prep.add_argument("--clarification", default="", help="answer a previous open question and rerun authoring")
    prep.add_argument("--proposal-file", help="reuse a saved typed ontology proposal without another model call")
    prep.add_argument("--provider", choices=("codex", "openai"), default="codex",
        help="authoring model provider (Codex CLI Luna by default; OpenAI API is optional)")
    prep.add_argument("--model", help="model ID override for the selected provider")
    prep.add_argument("--api-timeout", type=float, default=90,
        help="maximum seconds for the optional OpenAI API call (1–300)")
    interpret_parser = sub.add_parser("interpret", help="profile sources and stage a semantic map without requiring a detector or join")
    interpret_parser.add_argument("--source", action="append", required=True, help="local source file; repeat for separate tables")
    interpret_parser.add_argument("--goal", required=True, help="what you need to understand from these sources")
    interpret_parser.add_argument("--workspace", required=True)
    interpret_parser.add_argument("--clarification", default="")
    interpret_parser.add_argument("--source-context", default="",
        help="short trusted data-dictionary context; max 4000 characters")
    interpret_parser.add_argument("--source-context-file", help="read trusted data-dictionary context from this UTF-8 file")
    interpret_parser.add_argument("--provider", choices=("codex", "openai"), default="codex")
    interpret_parser.add_argument("--model", help="model ID override for the selected provider")
    interpret_parser.add_argument("--api-timeout", type=float, default=90)
    interpret_parser.add_argument("--sample-limit", type=int, default=5000)
    interpret_parser.add_argument("--focus-field", action="append", default=[],
        help="send only this table.field profile to the model; repeat to focus the authoring prompt")
    interpret_parser.add_argument("--focus-fields-file",
        help="read focused table.field names one per line; blank lines and # comments are ignored")
    lifecycle = sub.add_parser("lifecycle", help="profile, stage, replay, and explicitly approve an ontology version")
    lifecycle_sub = lifecycle.add_subparsers(dest="lifecycle_command", required=True)
    lifecycle_profile = lifecycle_sub.add_parser("profile", help="run the deterministic profile Lens and detect source changes")
    lifecycle_profile.add_argument("--source", action="append", required=True)
    lifecycle_profile.add_argument("--workspace", required=True)
    lifecycle_profile.add_argument("--dataset-id", default="default")
    lifecycle_profile.add_argument("--sample-limit", type=int, default=5000)
    lifecycle_stage = lifecycle_sub.add_parser("stage", help="run one gated semantic authoring Reaction")
    lifecycle_stage.add_argument("--workspace", required=True)
    lifecycle_stage.add_argument("--dataset-id", default="default")
    lifecycle_stage.add_argument("--goal", required=True)
    lifecycle_stage.add_argument("--clarification", default="")
    lifecycle_stage.add_argument("--source-context", default="")
    lifecycle_stage.add_argument("--source-context-file")
    lifecycle_stage.add_argument("--provider", choices=("codex", "openai"), default="codex")
    lifecycle_stage.add_argument("--model")
    lifecycle_stage.add_argument("--api-timeout", type=float, default=90)
    for command, help_text in (("replay", "replay dependent deterministic validation Reactions"),
                               ("approve", "explicitly approve a validated, fresh ontology")):
        child = lifecycle_sub.add_parser(command, help=help_text)
        child.add_argument("--workspace", required=True)
        child.add_argument("--dataset-id", default="default")
        child.add_argument("--candidate-id", required=True)
    lifecycle_status = lifecycle_sub.add_parser("status", help="show active, staged, and stale ontology versions")
    lifecycle_status.add_argument("--workspace", required=True)
    lifecycle_status.add_argument("--dataset-id", default="default")
    lifecycle_demo = lifecycle_sub.add_parser("demo", help="run a synthetic schema-evolution lifecycle using a labeled test double")
    lifecycle_demo.add_argument("--workspace", default="/tmp/reflex-ontology-lifecycle-demo")
    stream_demo = sub.add_parser("stream-demo", help="run ontology authoring through the durable event intake on synthetic logistics data")
    stream_demo.add_argument("--workspace", help="output directory (defaults to a new temporary directory)")
    prep.add_argument("--sample-limit", type=int, default=5000)
    prep.add_argument("--signal-entity", required=True)
    prep.add_argument("--signal-semantic", default="auto", help="semantic field; auto uses a uniquely profiled measure")
    prep.add_argument("--time-semantic", default="auto", help="semantic field; auto uses a uniquely parsed timestamp")
    prep.add_argument("--id-semantic", default="auto", help="semantic field; auto uses a unique non-time key candidate")
    prep.add_argument("--relationship-id")
    prep.add_argument("--multiplier", type=float, default=3.0)
    approve_parser = sub.add_parser("approve", help="explicitly approve a fresh staged ontology")
    approve_parser.add_argument("--workspace", required=True)
    score_parser = sub.add_parser("score", help="score later events with an approved deterministic Reaction")
    score_parser.add_argument("--workspace", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "profile":
            bundle = profile_sources(args.source, sample_limit=args.sample_limit)
            print(json.dumps(bundle.catalog.model_dump(mode="json"), indent=2))
            return 0
        if args.command == "prepare":
            if args.multiplier <= 0:
                raise ValueError("multiplier must be positive")
            result = prepare(args)
        elif args.command == "interpret":
            result = interpret(args)
        elif args.command == "lifecycle":
            from reflex.ontology_lifecycle import OntologyLifecycle, run_evolution_demo
            if args.lifecycle_command == "demo":
                result = run_evolution_demo(args.workspace)
            else:
                context = getattr(args, "source_context", "")
                if getattr(args, "source_context_file", None):
                    if context:
                        raise ValueError("use either --source-context or --source-context-file")
                    context = Path(args.source_context_file).expanduser().read_text(encoding="utf-8")
                manager = OntologyLifecycle(args.workspace, args.dataset_id,
                    sample_limit=getattr(args, "sample_limit", 5000))
                if args.lifecycle_command == "profile":
                    result = manager.profile(args.source)
                elif args.lifecycle_command == "stage":
                    result = manager.stage(goal=args.goal, clarification=args.clarification,
                        provider=args.provider, model=args.model, api_timeout=args.api_timeout,
                        source_context=context)
                elif args.lifecycle_command == "replay":
                    result = manager.replay(args.candidate_id)
                elif args.lifecycle_command == "approve":
                    result = manager.approve(args.candidate_id)
                else:
                    result = manager.status()
        elif args.command == "stream-demo":
            from reflex.ontology_stream_demo import run as run_stream_demo
            full = run_stream_demo(args.workspace)
            result = {"status": full["status"], "workspace": full["workspace"],
                "goal": full["goal"], "authoring_provider": full["provider"],
                "clarification_questions": full["clarification_exchange"]["questions"],
                "human_clarification": full["clarification_exchange"]["human_clarification"],
                "profile_evidence": full["profile_evidence"], "semantic_mapping": full["semantic_mapping"],
                "approval": full["approval"], "training_split": full["training_split"],
                "approved_threshold": full["approved_policy"]["threshold"],
                "heldback_rows": full["heldback_events"], "released_batches": full["released_batch_counts"],
                "runtime_restarted_after_batch": full["runtime_restarted_after_batch"],
                "batch_decisions_match": full["batch_decisions_match"], "label_metrics": full["label_metrics"],
                "duplicate_count": full["duplicate_retry"]["duplicates"], "late_arrivals": full["late_arrival_count"],
                "schema_change_status": full["schema_change_review"]["status"],
                "compatible_revision_status": full["revision_v2"]["status"],
                "serving_version_during_revision": full["serving_version_during_revision"],
                "runtime_model_calls": full["runtime_model_calls"],
                "external_actions": full["external_actions"], "report": full["artifacts"]["report"],
                "limitations": full["limitations"]}
        elif args.command == "approve":
            result = approve(args.workspace)
        else:
            result = score(args.workspace)
    except (FileNotFoundError, PermissionError, RuntimeError, ValueError) as error:
        parser.exit(2, f"reflex ontology: {error}\n")
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["approve", "interpret", "main", "prepare", "score"]
