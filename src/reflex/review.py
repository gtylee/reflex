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
        group = str(item.quality.get("review_group", item.quality.get("cohort", "all")))
        cohorts[group]["row_count"] += 1
        cohorts[group]["alert_count"] += int(is_flagged)
    breakdown, exemplars = _flag_drivers(package, flagged)
    # Preserve a low-scoring, unflagged example from each group represented
    # by a driver exemplar, rather than relying on the first few raw rows.
    exemplar_groups = {item["group"] for item in exemplars}
    comparable = {}
    for item in unflagged:
        group = item.quality.get("review_group", item.quality.get("cohort", "all"))
        old = comparable.get(group)
        if group in exemplar_groups and (old is None or item.value["score"] < old.value["score"]):
            comparable[group] = item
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
                        "threshold": package.threshold,
                        "comparator": package.manifest.get("comparator"),
                        "actual_alert_count": package.manifest["calibration_alert_count"],
                        "row_count": package.manifest["calibration_row_count"],
                        "group_source": package.manifest.get("calibration_group_source", "source_cohort"),
                        "groups": package.manifest.get("calibration_group_diagnostics", [])},
        "replay": {"observation_count": len(observations),
                   "alert_count": len(flagged),
                   "observed_alert_rate": len(flagged) / len(observations) if observations else 0.0,
                   "groups": [{"group": group, **counts,
                               "observed_alert_rate": counts["alert_count"] / counts["row_count"]}
                              for group, counts in sorted(cohorts.items())]},
        "flag_drivers": breakdown,
        "flagged_examples_by_driver": exemplars,
        "flagged_examples": [_example(item) for item in flagged[:max_examples]],
        "unflagged_examples": [_example(item) for item in unflagged[:max_examples]],
        "comparable_unflagged_examples": [_example(comparable[group]) for group in sorted(comparable)],
        "reviewer_verdicts": [verdict.model_dump(mode="json") for verdict in verdicts],
        "limitations": ["Replay is descriptive; it does not establish detection accuracy.",
                        "Score contributions are not causal explanations or probabilities."],
    }


def _exact_additive_contributions(observation: Observation, names: tuple[str, ...]) -> dict[str, float] | None:
    """Only aggregate finite, nonnegative contributions which sum to the score.

    Other explanation types (including non-additive model attributions) may
    still appear on an individual observation, but are not treated as a
    decomposition of the score across flags.
    """
    value = observation.value if isinstance(observation.value, Mapping) else {}
    contributions = value.get("feature_contributions")
    score = value.get("score")
    if (not isinstance(contributions, Mapping) or set(contributions) != set(names)
            or not value.get("contribution_semantics")):
        return None
    if any(not isinstance(v, (int, float)) or isinstance(v, bool)
           or not math.isfinite(v) or v < 0 for v in contributions.values()):
        return None
    if (not isinstance(score, (int, float)) or isinstance(score, bool)
            or not math.isfinite(score) or score <= 0
            or not math.isclose(math.fsum(contributions.values()), score, rel_tol=1e-9, abs_tol=1e-12)):
        return None
    return {name: float(contributions[name]) for name in names}


def _flag_drivers(package: FittedLensPackage, flagged: Sequence[Observation]):
    names = tuple(package.manifest["feature_schema"])
    counts = dict.fromkeys(names, 0)
    totals = dict.fromkeys(names, 0.0)
    exemplars: dict[str, Observation] = {}
    covered = 0
    for observation in flagged:
        contributions = _exact_additive_contributions(observation, names)
        if contributions is None:
            continue
        covered += 1
        principal = max(names, key=contributions.__getitem__)
        counts[principal] += 1
        for name, contribution in contributions.items():
            totals[name] += contribution
        old = exemplars.get(principal)
        if old is None or observation.value["score"] > old.value["score"]:
            exemplars[principal] = observation
    total = sum(totals.values())
    rows = [{"feature": name, "principal_flag_count": counts[name],
             "total_score_contribution": totals[name],
             "share_of_explained_flag_score": totals[name] / total if total else None}
            for name in names]
    rows.sort(key=lambda row: (-row["principal_flag_count"], -row["total_score_contribution"], row["feature"]))
    return {"attributed_flag_count": covered, "unattributed_flag_count": len(flagged) - covered,
            "semantics": ("Largest additive contribution defines the principal driver; ties use schema order. "
                          "Only exact nonnegative score decompositions are aggregated. Not causal attribution."),
            "features": rows}, [
        {"principal_driver": name, **_example(exemplars[name])}
        for name in (row["feature"] for row in rows) if name in exemplars
    ]


def _example(observation: Observation) -> dict[str, Any]:
    raw_value = observation.model_dump(mode="json").get("value")
    value = raw_value if isinstance(raw_value, Mapping) else {}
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
            "group": observation.quality.get("review_group", observation.quality.get("cohort", "all")),
            "feature_values": value.get("features"),
            "reference_label": value.get("reference_label"),
            "reference_values": value.get("feature_references"),
            "reference_details": value.get("reference_details"),
            "feature_residuals": value.get("feature_residuals"),
            "feature_contributions": drivers,
            "contribution_semantics": value.get("contribution_semantics")}


__all__ = ["ReviewVerdict", "ObservationVerdict", "VerdictLedger",
           "build_lens_review_report"]
