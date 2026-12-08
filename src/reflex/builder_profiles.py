"""Source mappings and statistical candidates for the Builder demo domains.

This module is intentionally outside ``reflex.core``. Both profiles share the
same generic lens-package lifecycle while keeping their data meanings here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from hashlib import sha256
import math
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

    def __init__(self, *, center: str, zero_spread_policy: str = "error",
                 fixed_domain_scale: float | None = None):
        self.center_method = center
        if zero_spread_policy not in {"error", "drop", "unit_scale", "fixed_domain_scale"}:
            raise ValueError("zero_spread_policy must be error, drop, unit_scale, or fixed_domain_scale")
        if zero_spread_policy == "fixed_domain_scale" and (
                fixed_domain_scale is None or not math.isfinite(fixed_domain_scale)
                or fixed_domain_scale <= 0):
            raise ValueError("fixed_domain_scale policy needs a positive fixed_domain_scale")
        self.zero_spread_policy = zero_spread_policy
        self.fixed_domain_scale = fixed_domain_scale
        self.lens_id = f"builder.review-signal.{center}"
        self.version = "1"

    def fit(self, rows: Sequence[EventWindowFeatures]) -> dict[str, float | str]:
        values = [float(row.feature_values["review_signal"]) for row in rows]
        center = median(values) if self.center_method == "median" else mean(values)
        deviations = [abs(value - center) for value in values]
        spread = median(deviations) * 1.4826
        range_scale = max(values) - min(values)
        scale = spread or range_scale
        decision = "robust_spread"
        if scale == 0:
            if self.zero_spread_policy == "error":
                raise ValueError(
                    "feature has zero training spread; choose drop, fixed domain scale, or explicit unit scale"
                )
            if self.zero_spread_policy == "drop":
                scale = 1.0
                decision = "dropped_zero_spread_feature"
            elif self.zero_spread_policy == "fixed_domain_scale":
                scale = float(self.fixed_domain_scale)
                decision = "fixed_domain_scale"
            else:
                scale = 1.0
                decision = "explicit_unit_scale"
        elif spread == 0:
            decision = "observed_range_fallback"
        return {"center": center, "scale": scale, "method": self.center_method,
                "zero_spread_decision": decision, "robust_spread": spread,
                "observed_range": range_scale}

    def validation_loss(self, model: Mapping[str, Any], rows: Sequence[EventWindowFeatures]) -> float:
        errors = [abs(float(row.feature_values["review_signal"]) - float(model["center"])) for row in rows]
        return float(median(errors))

    def score(self, model: Mapping[str, Any], rows: Sequence[EventWindowFeatures]) -> Sequence[float]:
        if model.get("zero_spread_decision") == "dropped_zero_spread_feature":
            return [0.0 for _ in rows]
        return [max(0.0, (float(row.feature_values["review_signal"]) - float(model["center"])) /
                    float(model["scale"])) for row in rows]

    def explain(self, model: Mapping[str, Any], row: EventWindowFeatures) -> Mapping[str, Any]:
        normalized = (0.0 if model.get("zero_spread_decision") == "dropped_zero_spread_feature" else
                      (float(row.feature_values["review_signal"]) - float(model["center"])) / float(model["scale"]))
        # This is an exact additive explanation for this one-sided 1-D score,
        # not a causal attribution or a probability.
        return {"observed": float(row.feature_values["review_signal"]),
                "expected": float(model["center"]), "scale": float(model["scale"]),
                "candidate_method": self.center_method,
                "feature_contributions": {"review_signal": max(0.0, normalized)},
                "contribution_semantics": "exact contribution to this one-feature score; not causal or probabilistic"}

    def fit_diagnostics(self, model: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"spread_method": "median_absolute_deviation_times_1.4826_then_observed_range",
                "robust_spread": float(model["robust_spread"]),
                "observed_range": float(model["observed_range"]),
                "zero_spread_decision": str(model["zero_spread_decision"]),
                "scale_used": float(model["scale"])}

    def encode(self, model: Mapping[str, Any]) -> Mapping[str, Any]:
        return dict(model)

    def decode(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        return dict(payload)


def candidates(*, zero_spread_policy: str = "error",
               fixed_domain_scale: float | None = None) -> tuple[RobustDeviationCandidate, ...]:
    """Offer equivalent mean/median profiles; training-only validation selects."""
    return (RobustDeviationCandidate(center="median", zero_spread_policy=zero_spread_policy,
                                     fixed_domain_scale=fixed_domain_scale),
            RobustDeviationCandidate(center="mean", zero_spread_policy=zero_spread_policy,
                                     fixed_domain_scale=fixed_domain_scale))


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
                  goal: str, review_rate: float, zero_spread_policy: str = "error",
                  fixed_domain_scale: float | None = None) -> FittedLensPackage:
    ordered = sorted(events, key=_timestamp)
    if len(ordered) < 10:
        raise ValueError("at least 10 historical events are needed for fit, selection, and calibration")
    rows = [feature_row(domain, event, source_field) for event in ordered]
    fit_rows, selection_rows, calibration_rows = _chronological_partitions(ordered, rows)
    fingerprint = sha256(json.dumps(ordered, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    if domain == "payment-exception":
        metadata = {"name": "review_signal", "label": "Payment amount",
                    "unit": "source amount unit",
                    "description": "The payment amount copied from the source event for review.",
                    "source_recipe": f"attributes.{source_field} copied to review_signal"}
    elif domain == "portfolio-news":
        metadata = {"name": "review_signal", "label": "Matched holding weight",
                    "unit": "source holding-weight unit",
                    "description": "The sum of portfolio weights for companies named in the news event.",
                    "source_recipe": ("intersect event attributes.companies with portfolio_holdings keys, "
                                      "sum the matched values, and map the result to review_signal")}
    else:
        raise ValueError(f"unsupported profile {domain!r}")
    return build_lens_package(fit_rows=fit_rows, selection_rows=selection_rows,
        calibration_rows=calibration_rows,
        candidates=candidates(zero_spread_policy=zero_spread_policy,
                              fixed_domain_scale=fixed_domain_scale), goal=goal,
        calibration_rate=review_rate, source_fingerprint=fingerprint,
        feature_metadata=(metadata,))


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
