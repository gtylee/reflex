"""Local, review-first conversational REFLEX authoring workflow.

The conversation may clarify a goal, but executable functions always come from
the host's allow-listed registry. This first pass deliberately supports two
small, transparent review profiles and never sends external actions.
"""

from __future__ import annotations

import json
from hashlib import sha256
import inspect
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from math import ceil
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict, Field, model_validator
from .contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from .core.models.events import ObservationEvent, stable_id
from .registry import FunctionRegistry
from .builder_profiles import feature_row, load_package, score as score_profile, train_package
from .review import build_lens_review_report


class BuilderSpec(BaseModel):
    """Typed, inspectable proposal persisted after explicit human approval."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    domain: Literal["payment-exception", "portfolio-news"]
    goal: str = Field(min_length=8, max_length=500)
    rationale: str = Field(min_length=8, max_length=500)
    source_field: str = Field(min_length=1, max_length=100)
    review_rate: float = Field(gt=0, lt=.5)
    zero_spread_policy: Literal["error", "drop", "unit_scale", "fixed_domain_scale"] = "error"
    fixed_domain_scale: float | None = Field(default=None, gt=0)
    review_only: Literal[True] = True
    function_ref: str
    version: int = Field(ge=1)

    @model_validator(mode="after")
    def validate_spread_policy(self) -> "BuilderSpec":
        if self.zero_spread_policy == "fixed_domain_scale" and self.fixed_domain_scale is None:
            raise ValueError("fixed_domain_scale policy requires an explicit positive fixed_domain_scale")
        if self.zero_spread_policy != "fixed_domain_scale" and self.fixed_domain_scale is not None:
            raise ValueError("fixed_domain_scale is only valid with the fixed_domain_scale policy")
        return self


class ChatModel(Protocol):
    def reply(self, messages: list[dict[str, str]]) -> str: ...


class DeterministicChat:
    """Predictable conversational test model; it cannot author executable code."""

    def reply(self, messages: list[dict[str, str]]) -> str:
        return "I can prepare a review-only proposal from fields in your sample. What field marks a payment exception or relevant portfolio news, and what should trigger review?"


class OllamaChat:
    """Minimal local Ollama chat client configured by REFLEX_OLLAMA_* variables."""

    def __init__(self, endpoint: str | None = None, model: str | None = None, timeout: float = 60):
        self.endpoint = (endpoint or os.getenv("REFLEX_OLLAMA_URL", "http://localhost:11434" )).rstrip("/")
        self.model = model or os.getenv("REFLEX_OLLAMA_MODEL", "qwen2.5:0.5b")
        self.timeout = timeout

    def reply(self, messages: list[dict[str, str]]) -> str:
        text, _usage = self.reply_with_usage(messages)
        return text

    def reply_with_usage(self, messages: list[dict[str, str]]) -> tuple[str, dict[str, int]]:
        body = json.dumps({"model": self.model, "messages": messages, "stream": False}).encode()
        request = Request(self.endpoint + "/api/chat", data=body,
                          headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(request, timeout=self.timeout) as response:
            payload = json.loads(response.read())
        usage = {key: int(payload.get(key, 0)) for key in ("prompt_eval_count", "eval_count")
                 if isinstance(payload.get(key), int)}
        return str(payload["message"]["content"]), usage


@dataclass
class BuilderSession:
    """Conversation plus one proposed, replayed, and explicitly approved spec."""

    model: ChatModel = field(default_factory=DeterministicChat)
    messages: list[dict[str, str]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    spec: BuilderSpec | None = None
    replay: dict[str, Any] | None = None
    approved: bool = False
    revision: int = 0
    package: Any = None
    package_path: Path | None = None

    def load_jsonl(self, path: str | Path) -> int:
        rows = [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
        if not rows:
            raise ValueError("sample file has no event records")
        if any(not isinstance(row, dict) for row in rows):
            raise ValueError("sample must contain JSON event objects")
        self.events = rows
        self.spec = self.replay = None
        self.package = None
        self.package_path = None
        self.approved = False
        return len(rows)

    def chat(self, text: str) -> str:
        self.messages.append({"role": "user", "content": text})
        response = self.model.reply(self.messages)
        self.messages.append({"role": "assistant", "content": response})
        return response

    def propose(self, *, domain: str, goal: str, rationale: str,
                source_field: str, review_rate: float = .1,
                zero_spread_policy: Literal["error", "drop", "unit_scale", "fixed_domain_scale"] = "error",
                fixed_domain_scale: float | None = None) -> BuilderSpec:
        if not self.events:
            raise ValueError("load historical JSONL events before proposing a lens")
        supported = {"payment-exception": ("payment.exception.review@1", {"amount"}),
                     "portfolio-news": ("portfolio.news.review@1", {"portfolio_overlap"})}
        if domain not in supported:
            raise ValueError("unsupported goal domain; choose payment-exception or portfolio-news")
        function_ref, fields = supported[domain]
        supported_row = (lambda row: "amount" in row.get("attributes", row)) if domain == "payment-exception" else (
            lambda row: all(key in row.get("attributes", row) for key in ("companies", "portfolio_holdings")))
        if source_field not in fields or not all(supported_row(row) for row in self.events):
            raise ValueError(f"sample does not support field {source_field!r}")
        self.revision += 1
        self.spec = BuilderSpec(domain=domain, goal=goal, rationale=rationale, source_field=source_field,
                                review_rate=review_rate, function_ref=function_ref,
                                zero_spread_policy=zero_spread_policy,
                                fixed_domain_scale=fixed_domain_scale,
                                version=self.revision)
        self.package = train_package(self.events, domain=domain, source_field=source_field,
                                     goal=goal, review_rate=review_rate,
                                     zero_spread_policy=zero_spread_policy,
                                     fixed_domain_scale=fixed_domain_scale)
        self.approved = False
        self.replay = self._replay()
        return self.spec

    def refine(self, **changes: Any) -> BuilderSpec:
        if self.spec is None:
            raise ValueError("propose a lens before refining")
        allowed = {"goal", "rationale", "source_field", "review_rate",
                   "zero_spread_policy", "fixed_domain_scale"}
        if set(changes) - allowed:
            raise ValueError("only goal, rationale, source field, or review rate can be refined")
        self.revision += 1
        self.spec = BuilderSpec.model_validate({**self.spec.model_dump(), **changes,
                                                "version": self.revision})
        self.package = train_package(self.events, domain=self.spec.domain,
                                     source_field=self.spec.source_field,
                                     goal=self.spec.goal, review_rate=self.spec.review_rate,
                                     zero_spread_policy=self.spec.zero_spread_policy,
                                     fixed_domain_scale=self.spec.fixed_domain_scale)
        self.approved = False
        self.replay = self._replay()
        return self.spec

    def approve(self, path: str | Path) -> Path:
        if self.spec is None or self.replay is None:
            raise ValueError("build and replay a proposal before approval")
        self.approved = True
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        package_path = target.with_name(target.stem + f".v{self.spec.version}.lens.json")
        self.package.save(package_path)
        self.package_path = package_path
        output = {"spec": self.spec.model_dump(mode="json"), "approved": True,
                  "approved_at": datetime.now(timezone.utc).isoformat(),
                  "replay": self.replay,
                  "lens_package": package_path.name,
                  "runtime_artifact_sha256": self.function_registry().artifact_digest(self.reaction()),
                  "provider_metadata": (self.model.provider_metadata() if hasattr(self.model, "provider_metadata")
                                       else {"provider": type(self.model).__name__}),
                  "safety": "review-only; no external action is enabled"}
        target.write_text(json.dumps(output, indent=2) + "\n")
        return target

    @classmethod
    def load_approved(cls, path: str | Path, *, model: ChatModel | None = None) -> "BuilderSession":
        """Restore an approved, typed configuration without restoring code."""
        record = json.loads(Path(path).read_text())
        if record.get("approved") is not True or record.get("safety") != "review-only; no external action is enabled":
            raise ValueError("saved builder configuration is not approved and review-only")
        session = cls(model=model or DeterministicChat())
        session.spec = BuilderSpec.model_validate(record["spec"])
        session.revision = session.spec.version
        session.replay = record["replay"]
        session.package_path = Path(path).parent / record["lens_package"]
        session.package = load_package(str(session.package_path), session.spec.domain)
        session.approved = True
        return session

    def score_new(self, event: dict[str, Any]) -> dict[str, Any]:
        if not self.approved or self.spec is None:
            raise ValueError("approval is required before scoring new events")
        return self._score(event)

    def reaction(self) -> ReactionDefinition:
        """Return the typed review-only Reaction represented by the approved spec."""
        if not self.approved or self.spec is None:
            raise ValueError("approval is required before creating a Reaction")
        return ReactionDefinition(
            reaction_id="reflex.builder." + self.spec.domain,
            version=str(self.spec.version), subscriptions=("payment.review",) if self.spec.domain == "payment-exception" else ("news.story",),
            nodes=(ReactionNode(node_id="review", function=FunctionRef(
                function_id=self.spec.function_ref.rsplit("@", 1)[0],
                version=self.spec.function_ref.rsplit("@", 1)[1], kind="lens"),
                accepts_event_types=("payment.review",) if self.spec.domain == "payment-exception" else ("news.story",)),),
        )

    def function_registry(self) -> FunctionRegistry:
        """Bind only the approved, fixed review function to the allow-list."""
        if not self.approved or self.spec is None:
            raise ValueError("approval is required before registering a function")
        registry = FunctionRegistry()
        ref = self.spec.function_ref.rsplit("@", 1)
        function_ref = FunctionRef(function_id=ref[0], version=ref[1], kind="lens")
        artifact_digest = self.runtime_artifact_digest()

        def review(event, _state):
            result = self.score_new(event.model_dump(mode="json"))
            observed = ObservationEvent(
                event_id=stable_id(function_ref.ref, event.event_id, str(self.spec.version)),
                event_type="observation.builder_review", event_time=event.event_time,
                entity_ids=event.entity_ids, source="reflex-builder:" + function_ref.ref,
                parent_event_ids=(event.event_id,), causation_id=event.event_id,
                lens_id=function_ref.function_id, lens_version=function_ref.version,
                subject=event.entity_ids[0] if event.entity_ids else event.event_id,
                payload={"value": result, "action": "review" if result["is_anomaly"] else "record",
                         "external_action_enabled": False})
            return [observed]

        registry.register(function_ref, review, description="Review-only approved Builder lens",
                          provider="reflex.builder", provider_version="1",
                          artifact_digest=artifact_digest)
        return registry

    def runtime_artifact_digest(self, package_path: str | Path | None = None) -> str:
        """Digest the Builder implementation and exact fitted lens package."""
        if self.spec is None:
            raise ValueError("an approved Builder spec is required to identify its runtime artifact")
        target = Path(package_path) if package_path is not None else self.package_path
        if target is None or not target.is_file():
            raise ValueError("the fitted lens package is unavailable for runtime identity")
        parts = {
            "spec": self.spec.model_dump(mode="json"),
            "package_sha256": sha256(target.read_bytes()).hexdigest(),
            "implementation": sha256((inspect.getsource(BuilderSession._score) +
                inspect.getsource(BuilderSession.function_registry)).encode()).hexdigest(),
        }
        return sha256(json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _score(self, event: dict[str, Any]) -> dict[str, Any]:
        assert self.spec is not None
        if self.package is None:
            raise ValueError("the fitted lens package is unavailable")
        result = score_profile(self.package, self.spec.domain, self.spec.source_field, event)
        return {**result, "action": "review" if result["is_anomaly"] else "record",
                "review_only": True}

    def _replay(self) -> dict[str, Any]:
        scored = [(event, self._score(event)) for event in self.events]
        alerts = [result for _, result in scored if result["is_anomaly"]]
        examples = []
        for wanted in (True, False):
            match = next(((event, result) for event, result in scored if result["is_anomaly"] is wanted), None)
            if match:
                examples.append({"event": match[0], "result": match[1]})
        manifest = self.package.manifest if self.package is not None else {}
        requested_rate = manifest.get("calibration_rate")
        review_report = None
        if self.package is not None and self.spec is not None:
            report_rows = [feature_row(self.spec.domain, event, self.spec.source_field)
                           for event in self.events]
            review_report = build_lens_review_report(self.package, self.package.score(report_rows))
        return {"event_count": len(scored), "alert_count": len(alerts),
                "alert_rate": len(alerts) / len(scored),
                "review_budget": {"calibration_rate": requested_rate,
                                  "equivalent_reviews_for_sample": ceil(len(scored) * requested_rate)
                                  if requested_rate is not None else None},
                "calibration": {"requested_review_rate": manifest.get("calibration_rate"),
                                "calibration_rows": manifest.get("calibration_row_count"),
                                "calibration_alerts": manifest.get("calibration_alert_count"),
                                "threshold": manifest.get("threshold"),
                                "candidate_selection": manifest.get("candidate_selection"),
                                "selected_candidate": manifest.get("candidate_ref"),
                                "feature_metadata": manifest.get("feature_metadata"),
                                "fit_diagnostics": manifest.get("fit_diagnostics"),
                                "group_flag_rates": manifest.get("calibration_group_diagnostics"),
                                "source_fingerprint": manifest.get("source_fingerprint")},
                "examples": examples,
                "review_report": review_report,
                "warning": "Historical replay is illustrative; labels were not supplied or used."}


__all__ = ["BuilderSpec", "BuilderSession", "ChatModel", "DeterministicChat", "OllamaChat"]
