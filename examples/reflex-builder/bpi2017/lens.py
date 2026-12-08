"""BPI process profile lenses; all event-log semantics stay in this example."""

from collections.abc import Mapping, Sequence
from statistics import median
from typing import Any

import numpy as np
from sklearn.cluster import KMeans

from reflex.core.models.features import EventWindowFeatures

FEATURES = ("event_count", "duration_hours", "activity_count", "resource_count",
            "offer_count", "rework_count")
FEATURE_METADATA = (
    {"name": "event_count", "label": "Process events", "unit": "events",
     "description": "Number of non-outcome process events in a completed application.",
     "source_recipe": "count case events excluding final status activities"},
    {"name": "duration_hours", "label": "Process duration", "unit": "hours",
     "description": "Elapsed time from first to last eligible process event.",
     "source_recipe": "(last eligible event time - first eligible event time) in hours"},
    {"name": "activity_count", "label": "Distinct activities", "unit": "activities",
     "description": "Number of distinct non-outcome activity types in an application.",
     "source_recipe": "count unique eligible event types"},
    {"name": "resource_count", "label": "Distinct resources", "unit": "resources",
     "description": "Number of distinct nonempty resource identifiers across eligible process events.",
     "source_recipe": "count unique nonempty org:resource values"},
    {"name": "offer_count", "label": "Offers created", "unit": "offers",
     "description": "Number of offer creation events.",
     "source_recipe": "count eligible events whose type is O_Create Offer"},
    {"name": "rework_count", "label": "Repeated activities", "unit": "events",
     "description": "Activity instances beyond the first occurrence of each activity type.",
     "source_recipe": "sum max(0, count(activity) - 1) across eligible activity types"},
)


def _matrix(rows, centers, scales):
    return np.asarray([[(row.feature_values[name] - centers[i]) / scales[i]
                        for i, name in enumerate(FEATURES)] for row in rows], dtype=float)


def _robust_stats(rows, zero_spread_scales):
    centers = [median(row.feature_values[name] for row in rows) for name in FEATURES]
    raw_scales = [1.4826 * median(abs(row.feature_values[name] - centers[i]) for row in rows)
                  for i, name in enumerate(FEATURES)]
    scales, decisions = [], {}
    for name, spread in zip(FEATURES, raw_scales, strict=True):
        if spread > 0:
            scales.append(spread)
            decisions[name] = {"robust_spread": spread, "scale_used": spread,
                               "decision": "robust_spread"}
        elif name in zero_spread_scales:
            scale = zero_spread_scales[name]
            if not np.isfinite(scale) or scale <= 0:
                raise ValueError(f"zero-spread domain scale for {name} must be positive and finite")
            scales.append(scale)
            decisions[name] = {"robust_spread": spread, "scale_used": scale,
                               "decision": "fixed_domain_scale"}
        else:
            raise ValueError(f"feature {name} has zero robust spread; supply an explicit domain scale")
    return centers, scales, decisions


class ProcessProfileCandidate:
    """Pooled robust profile or a robustly scaled KMeans peer profile."""

    lens_id = "bpi2017.application-process"
    feature_names = FEATURES
    metric_name = "median_normalized_reconstruction_error"
    provider = "examples.reflex-builder.bpi2017"
    provider_version = "1"

    def __init__(self, *, clusters: int, zero_spread_scales: Mapping[str, float] | None = None):
        self.clusters = clusters
        self.zero_spread_scales = dict(zero_spread_scales or {})
        self.version = "clustered-v1" if clusters else "pooled-v1"

    def fit(self, rows: Sequence[EventWindowFeatures]) -> dict[str, Any]:
        centers, scales, decisions = _robust_stats(rows, self.zero_spread_scales)
        values = _matrix(rows, centers, scales)
        model: dict[str, Any] = {"centers": centers, "scales": scales, "cluster_centers": [],
                                 "scale_decisions": decisions}
        if self.clusters:
            cluster_count = min(self.clusters, max(2, len(rows) // 1000))
            fitted = KMeans(n_clusters=cluster_count, n_init=10, random_state=17).fit(values)
            model["cluster_centers"] = fitted.cluster_centers_.tolist()
        return model

    def _residual(self, model: Mapping[str, Any], row: EventWindowFeatures):
        values = _matrix([row], model["centers"], model["scales"])[0]
        if not model["cluster_centers"]:
            return values, "pooled", np.zeros(len(FEATURES))
        centers = np.asarray(model["cluster_centers"], dtype=float)
        distances = np.mean(np.abs(centers - values), axis=1)
        nearest = int(np.argmin(distances))
        reference = centers[nearest]
        return values - reference, f"cluster-{nearest + 1}", reference

    def review_group(self, model: Mapping[str, Any], row: EventWindowFeatures) -> str:
        return self._residual(model, row)[1]

    def validation_loss(self, model: Mapping[str, Any], rows: Sequence[EventWindowFeatures]) -> float:
        return median(self.score(model, rows))

    def score(self, model: Mapping[str, Any], rows: Sequence[EventWindowFeatures]) -> list[float]:
        return [float(np.mean(np.abs(self._residual(model, row)[0]))) for row in rows]

    def explain(self, model: Mapping[str, Any], row: EventWindowFeatures) -> Mapping[str, Any]:
        residual, cluster, reference = self._residual(model, row)
        centers, scales = np.asarray(model["centers"]), np.asarray(model["scales"])
        reference_raw = centers + reference * scales
        # The exact score is mean absolute normalized residual. The contribution
        # of feature i is its absolute residual divided by the number of features.
        contributions = np.abs(residual) / len(FEATURES)
        return {
            "cluster": cluster,
            "features": dict(row.feature_values),
            "feature_residuals": dict(zip(FEATURES, residual.tolist(), strict=True)),
            "feature_contributions": dict(zip(FEATURES, contributions.tolist(), strict=True)),
            "contribution_semantics": "absolute normalized residual divided by feature count; "
                                      "additive to the peer-distance score, not causal or probabilistic",
            "feature_references": dict(zip(FEATURES, reference_raw.tolist(), strict=True)),
            "reference_label": "Assigned peer centre" if cluster != "pooled" else "Pooled median",
            "reference_details": {
                "label": "Pooled median",
                "values": dict(zip(FEATURES, centers.tolist(), strict=True)),
                "scales": dict(zip(FEATURES, scales.tolist(), strict=True)),
            },
        }

    def fit_diagnostics(self, model: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"feature_scale_decisions": model.get("scale_decisions", {}),
                "spread_method": "MAD times 1.4826 with explicit domain scales for zero MAD",
                "peer_assignment": "nearest fitted centre by mean absolute normalized distance"}

    def encode(self, model: Mapping[str, Any]) -> Mapping[str, Any]:
        return model

    def decode(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        return dict(payload)


# One natural unit for each count, and one hour for duration. These decisions
# are explicit example policy and are recorded whenever MAD is zero.
ZERO_SPREAD_SCALES = dict.fromkeys(FEATURES, 1.0)
CANDIDATES = (ProcessProfileCandidate(clusters=0, zero_spread_scales=ZERO_SPREAD_SCALES),
              ProcessProfileCandidate(clusters=4, zero_spread_scales=ZERO_SPREAD_SCALES))
