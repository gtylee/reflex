"""Reusable, version-bound reports and human verdicts for REFLEX observations."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from enum import StrEnum
import math
from typing import Any, Mapping, Sequence
from uuid import uuid4

from .core.lens_builder import FittedLensPackage
from .core.models.lenses import Observation
from .core.models.base import FrozenModel
from .core.storage import StateStore


class ReviewVerdict(StrEnum):
    USEFUL = "useful"
    NOT_USEFUL = "not_useful"
    NEEDS_CONTEXT = "needs_context"


class ObservationVerdict(FrozenModel):
    """Append-only human judgement pinned to one observation and lens version."""

    verdict_id: str
    observation_id: str
    lens_id: str
    lens_version: str
    package_sha256: str
    verdict: ReviewVerdict
    reviewer_id: str
    rationale: str
    created_at: datetime


class VerdictLedger:
    """Persist reviewer labels as knowledge, never as implicit training labels."""

    def __init__(self, state: StateStore):
        self.state = state

    def record(self, observation: Observation, *, verdict: ReviewVerdict | str,
               reviewer_id: str, rationale: str) -> ObservationVerdict:
        if not reviewer_id.strip():
            raise ValueError("reviewer identity is required")
        if len(rationale.strip()) < 3:
            raise ValueError("review rationale must explain the judgement")
        package_sha256 = str(observation.provenance.get("package_sha256", "")).strip()
        if not package_sha256:
            raise ValueError("observation must identify its fitted package digest")
        record = ObservationVerdict(
            verdict_id=str(uuid4()), observation_id=observation.observation_id,
            lens_id=observation.lens_id, lens_version=observation.lens_version,
            package_sha256=package_sha256,
            verdict=verdict, reviewer_id=reviewer_id.strip(),
            rationale=rationale.strip(), created_at=datetime.now(timezone.utc))
        self.state.set("knowledge", f"review-verdict:{record.verdict_id}",
                       record.model_dump(mode="json"),
                       f"reviewer verdict attached to {record.observation_id}"
                       f" for {record.lens_id}@{record.lens_version}")
        return record

    def for_observation(self, observation_id: str) -> list[ObservationVerdict]:
        records = self.state.snapshot("knowledge")
        prefix = "review-verdict:"
        matches = [ObservationVerdict.model_validate(value)
                   for key, value in records.items()
                   if key.startswith(prefix) and value.get("observation_id") == observation_id]
        return sorted(matches, key=lambda item: (item.created_at, item.verdict_id))


def build_lens_review_report(package: FittedLensPackage,
                             observations: Sequence[Observation], *,
                             verdicts: Sequence[ObservationVerdict] = (),
                             max_examples: int = 5) -> dict[str, Any]:
    """Build a stable evidence-first report from one fitted package and its scores."""
    if max_examples < 1:
        raise ValueError("max_examples must be positive")
    observations = tuple(sorted(observations,
                                key=lambda item: (item.window_start, item.subject, item.observation_id)))
    verdicts = tuple(sorted(verdicts, key=lambda item: (item.created_at, item.verdict_id)))
    for observation in observations:
        if (observation.lens_id != package.lens_id
                or observation.lens_version != package.version):
            raise ValueError("report observations must belong to this exact lens package")
        if observation.provenance.get("package_sha256") != package.manifest["package_sha256"]:
            raise ValueError("report observations must belong to this exact lens package")
    marked = [(item, isinstance(item.value, Mapping) and bool(item.value.get("is_anomaly")))
              for item in observations]
    flagged = [item for item, is_flagged in marked if is_flagged]
    unflagged = [item for item, is_flagged in marked if not is_flagged]
    observation_ids = {item.observation_id for item in observations}
    for verdict in verdicts:
        if (verdict.observation_id not in observation_ids
                or verdict.lens_id != package.lens_id
                or verdict.lens_version != package.version
                or verdict.package_sha256 != package.manifest["package_sha256"]):
            raise ValueError("report verdicts must belong to an included observation and exact lens package")
    cohorts: dict[str, dict[str, int]] = defaultdict(lambda: {"row_count": 0, "alert_count": 0})
    for item, is_flagged in marked:
        group = str(item.quality.get("cohort", "all"))
        cohorts[group]["row_count"] += 1
        cohorts[group]["alert_count"] += int(is_flagged)
    return {
        "report_format": "reflex.lens-review.v1",
        "lens": {"lens_id": package.lens_id, "lens_version": package.version,
                 "package_sha256": package.manifest["package_sha256"],
                 "goal": package.manifest["goal"]},
        "feature_metadata": package.manifest.get("feature_metadata", []),
        "feature_metadata_complete": bool(package.manifest.get("feature_metadata_complete", False)),
        "source_fingerprint": package.manifest.get("source_fingerprint"),
        "data_splits": {name: {key: package.manifest.get(key) for key in keys}
                        for name, keys in {
                            "fit": ("fit_row_count", "fit_start", "fit_end"),
                            "selection": ("selection_row_count", "selection_start", "selection_end"),
                            "calibration": ("calibration_row_count", "calibration_start", "calibration_end"),
                        }.items()},
        "candidate_selection": {"metric": package.manifest.get("selection_metric"),
                                "selected_candidate": package.manifest.get("candidate_ref"),
                                "selected_loss": package.manifest.get("selection_loss"),
                                "candidates": package.manifest.get("candidate_selection", [])},
        "fit_diagnostics": package.manifest.get("fit_diagnostics", {}),
        "calibration": {"requested_pooled_rate": package.manifest["calibration_rate"],
                        "actual_alert_count": package.manifest["calibration_alert_count"],
                        "row_count": package.manifest["calibration_row_count"],
                        "groups": package.manifest.get("calibration_group_diagnostics", [])},
        "replay": {"observation_count": len(observations),
                   "alert_count": len(flagged),
                   "observed_alert_rate": len(flagged) / len(observations) if observations else 0.0,
                   "groups": [{"group": group, **counts,
                               "observed_alert_rate": counts["alert_count"] / counts["row_count"]}
                              for group, counts in sorted(cohorts.items())]},
        "flagged_examples": [_example(item) for item in flagged[:max_examples]],
        "unflagged_examples": [_example(item) for item in unflagged[:max_examples]],
        "reviewer_verdicts": [verdict.model_dump(mode="json") for verdict in verdicts],
        "limitations": ["Replay is descriptive; it does not establish detection accuracy.",
                        "Score contributions are not causal explanations or probabilities."],
    }


def _example(observation: Observation) -> dict[str, Any]:
    value = observation.value if isinstance(observation.value, Mapping) else {}
    contributions = value.get("feature_contributions", {})
    drivers = []
    if isinstance(contributions, Mapping):
        for name, contribution in contributions.items():
            if isinstance(contribution, (int, float)) and not isinstance(contribution, bool) \
                    and math.isfinite(float(contribution)):
                drivers.append({"feature": str(name), "contribution": float(contribution)})
    drivers.sort(key=lambda item: (-abs(item["contribution"]), item["feature"]))
    return {"observation_id": observation.observation_id,
            "subject": observation.subject,
            "window_start": observation.window_start.isoformat(),
            "window_end": observation.window_end.isoformat(),
            "supporting_event_ids": list(observation.supporting_event_ids),
            "score": value.get("score"), "threshold": value.get("threshold"),
            "reason": value.get("reason"),
            "feature_contributions": drivers,
            "contribution_semantics": value.get("contribution_semantics")}


__all__ = ["ReviewVerdict", "ObservationVerdict", "VerdictLedger",
           "build_lens_review_report"]
