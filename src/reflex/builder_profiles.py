"""Source mappings and statistical candidates for the Builder demo domains.

This module is intentionally outside ``reflex.core``. Both profiles share the
same generic lens-package lifecycle while keeping their data meanings here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from hashlib import sha256
import json
from statistics import mean, median
from types import SimpleNamespace
from typing import Any

from reflex.core.lens_builder import FittedLensPackage, build_lens_package, load_lens_package
from reflex.core.models.features import EventWindowFeatures
from reflex.experiments.portfolio_functions import assess_exposure


class RobustDeviationCandidate:
    """Mean or median residual score with a fitted training-only scale."""

    feature_names = ("review_signal",)
    metric_name = "median_absolute_error"
    provider = "reflex.builder.profiles"
    provider_version = "1"

    def __init__(self, *, center: str):
        self.center_method = center
        self.lens_id = f"builder.review-signal.{center}"
        self.version = "1"

    def fit(self, rows: Sequence[EventWindowFeatures]) -> dict[str, float | str]:
        values = [float(row.feature_values["review_signal"]) for row in rows]
        center = median(values) if self.center_method == "median" else mean(values)
        deviations = [abs(value - center) for value in values]
        spread = median(deviations) * 1.4826
        scale = spread or (max(values) - min(values)) or 1.0
        return {"center": center, "scale": scale, "method": self.center_method}

    def validation_loss(self, model: Mapping[str, Any], rows: Sequence[EventWindowFeatures]) -> float:
        errors = [abs(float(row.feature_values["review_signal"]) - float(model["center"])) for row in rows]
        return float(median(errors))

    def score(self, model: Mapping[str, Any], rows: Sequence[EventWindowFeatures]) -> Sequence[float]:
        return [max(0.0, (float(row.feature_values["review_signal"]) - float(model["center"])) /
                    float(model["scale"])) for row in rows]

    def explain(self, model: Mapping[str, Any], row: EventWindowFeatures) -> Mapping[str, Any]:
        return {"observed": float(row.feature_values["review_signal"]),
                "expected": float(model["center"]), "scale": float(model["scale"]),
                "candidate_method": self.center_method}

    def encode(self, model: Mapping[str, Any]) -> Mapping[str, Any]:
        return dict(model)

    def decode(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        return dict(payload)


def candidates() -> tuple[RobustDeviationCandidate, ...]:
    """Offer equivalent mean/median profiles; training-only validation selects."""
    return (RobustDeviationCandidate(center="median"), RobustDeviationCandidate(center="mean"))


def feature_value(domain: str, event: Mapping[str, Any], source_field: str) -> float:
    attrs = event.get("attributes", event)
    if domain == "payment-exception":
        value = attrs.get(source_field)
        if isinstance(value, bool) or not isinstance(value, (float, int)):
            raise ValueError(f"payment field {source_field!r} must be numeric")
        return float(value)
    # Reuse the repository's portfolio lens for entity-to-holdings mapping.
    if domain == "portfolio-news":
        story = SimpleNamespace(event_id=str(event.get("event_id", "news")),
                                event_time=_timestamp(event),
                                correlation_id=event.get("correlation_id"),
                                entity_ids=tuple(attrs.get("companies", ())),
                                payload={"companies": list(attrs.get("companies", ())),
                                         "headline": attrs.get("headline", ""),
                                         "story_id": event.get("event_id", "news")})
        holdings = attrs.get("portfolio_holdings", {})
        observations = assess_exposure(story, {"portfolio": {"holdings": holdings,
                                                               "manager_id": "builder-review"}})
        if not observations:
            return 0.0
        return float(observations[0].payload["exposure_value"])
    raise ValueError(f"unsupported profile {domain!r}")


def feature_row(domain: str, event: Mapping[str, Any], source_field: str) -> EventWindowFeatures:
    start = _timestamp(event)
    return EventWindowFeatures(subject=(event.get("entity_ids") or [event.get("event_id", "unknown")])[0],
        window_start=start, window_end=start + timedelta(seconds=1),
        feature_values={"review_signal": feature_value(domain, event, source_field)},
        supporting_event_ids=(str(event["event_id"]),), event_count=1, cohort=domain)


def train_package(events: Sequence[Mapping[str, Any]], *, domain: str, source_field: str,
                  goal: str, review_rate: float) -> FittedLensPackage:
    ordered = sorted(events, key=_timestamp)
    if len(ordered) < 10:
        raise ValueError("at least 10 historical events are needed for fit, selection, and calibration")
    rows = [feature_row(domain, event, source_field) for event in ordered]
    fit_rows, selection_rows, calibration_rows = _chronological_partitions(ordered, rows)
    fingerprint = sha256(json.dumps(ordered, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    return build_lens_package(fit_rows=fit_rows, selection_rows=selection_rows,
        calibration_rows=calibration_rows, candidates=candidates(), goal=goal,
        calibration_rate=review_rate, source_fingerprint=fingerprint)


def _chronological_partitions(events: Sequence[Mapping[str, Any]], rows: Sequence[EventWindowFeatures]):
    """Split by timestamp groups so simultaneous records cannot cross partitions."""
    groups: list[list[EventWindowFeatures]] = []
    current_time = None
    for event, row in zip(events, rows, strict=True):
        timestamp = _timestamp(event)
        if timestamp != current_time:
            groups.append([])
            current_time = timestamp
        groups[-1].append(row)
    if len(groups) < 5:
        raise ValueError("at least five distinct timestamps are needed for time-grouped fit, selection, and calibration")
    # Keep three chronological blocks near 60/20/20 while preserving at least
    # one timestamp group in each and avoiding overlap between equal timestamps.
    fit_end = max(1, min(len(groups) - 2, round(len(groups) * .6)))
    selection_end = max(fit_end + 1, min(len(groups) - 1, round(len(groups) * .8)))
    flatten = lambda block: [row for group in block for row in group]
    return (flatten(groups[:fit_end]), flatten(groups[fit_end:selection_end]),
            flatten(groups[selection_end:]))


def score(package: FittedLensPackage, domain: str, source_field: str,
          event: Mapping[str, Any]) -> dict[str, Any]:
    observation = package.score([feature_row(domain, event, source_field)])[0]
    return {**dict(observation.value), "event_id": event.get("event_id"),
            "evidence": list(observation.supporting_event_ids),
            "lens_id": observation.lens_id, "lens_version": observation.lens_version}


def load_package(path: str, domain: str) -> FittedLensPackage:
    return load_lens_package(path, candidates())


def _timestamp(event: Mapping[str, Any]) -> datetime:
    value = event.get("event_time") or event.get("timestamp")
    if not value:
        raise ValueError("each source event needs an event_time or timestamp")
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("source timestamps must include a timezone")
    return parsed


__all__ = ["RobustDeviationCandidate", "candidates", "feature_value", "feature_row",
           "train_package", "score", "load_package"]
