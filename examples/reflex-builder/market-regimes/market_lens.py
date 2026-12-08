"""Cheap conditional variability forecast versus one level-two path feature."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from functools import partial
from math import expm1, isfinite, log1p
from statistics import median
from typing import Any

import numpy as np

from reflex.contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from reflex.core import FittedLensPackage
from reflex.core.models.features import EventWindowFeatures
from reflex.registry import FunctionSpec
from market_source import FEATURES, HOUR

LENS_ID = "market.half-hour-variability"
EVENT_TYPE = "market.hour-completed"
TARGET, CONTEXT, MOVE, AREA = FEATURES
RIDGE = .05


def _input(row, fields):
    # Both path direction and time-price area enter as magnitude: this
    # deliberately predicts variability, not market direction.
    return [log1p(abs(row.feature_values[field])) for field in fields]


def _center_scale(values: np.ndarray) -> tuple[float,float]:
    center = float(np.median(values))
    scale = float(1.4826 * np.median(np.abs(values-center)))
    if not isfinite(scale) or scale <= 1e-12:
        raise ValueError("training residual has zero robust spread; refuse calibration")
    return center, scale


def _grouped(rows):
    groups = defaultdict(list)
    for row in rows:
        if row.feature_values[TARGET] < 0 or row.feature_values[CONTEXT] < 0:
            raise ValueError("realized variability must be nonnegative")
        groups[row.subject].append(row)
    return groups


class VariabilityCandidate:
    """Predict log(1 + observed variability in bp) from earlier-half features."""

    lens_id = LENS_ID
    feature_names = FEATURES
    metric_name = "series_balanced_median_absolute_log_error_with_signature_penalty"
    provider = "examples.reflex-builder.market-regimes"
    provider_version = "1"

    def __init__(self, version: str, fields: tuple[str,...], penalty: float = 1.):
        self.version, self.fields, self.penalty = version, fields, penalty

    def fit(self, rows: Sequence[EventWindowFeatures]) -> dict[str,Any]:
        fitted = {}
        for series, group in sorted(_grouped(rows).items()):
            if len(group) < 30:
                raise ValueError("market series has fewer than 30 training windows; abstain")
            y = np.array([log1p(row.feature_values[TARGET]) for row in group])
            x = np.array([_input(row,self.fields) for row in group])
            if self.fields:
                center = x.mean(axis=0); scale = x.std(axis=0)
                active = scale > 1e-12
                active_names = [field for field,keep in zip(self.fields,active,strict=True) if keep]
                dropped = [field for field,keep in zip(self.fields,active,strict=True) if not keep]
                center, scale = center[active], scale[active]
                z = (x[:,active]-center)/scale if active_names else np.empty((len(y),0))
            else:
                center=scale=np.empty(0); z=np.empty((len(y),0)); active_names=[]; dropped=[]
            # Ridge on standardized features, unpenalized intercept. Fit uses
            # conditional mean log-RV, then center residual median on training.
            beta = np.linalg.solve(z.T@z/len(y)+RIDGE*np.eye(z.shape[1]),
                z.T@(y-y.mean())/len(y)) if z.shape[1] else np.empty(0)
            intercept = float(np.median(y-z@beta))
            residual = y-(intercept+z@beta)
            _, residual_scale = _center_scale(residual)
            fitted[series] = {"training_rows": len(group), "active_fields": active_names,
                "dropped_zero_spread_fields": dropped, "means": center.tolist(),
                "stddevs": scale.tolist(), "coefficients": beta.tolist(),
                "intercept": intercept, "residual_scale": residual_scale,
                "median_observed_rv_bps": median(row.feature_values[TARGET] for row in group)}
        return {"groups": fitted, "ridge": RIDGE, "selection_penalty_factor": self.penalty,
                "unknown_group_policy": "abstain (raise; do not compare currencies with unrelated scale)"}

    def _predict(self, model: Mapping[str,Any], row: EventWindowFeatures) -> tuple[float,float]:
        try:
            group = model["groups"][row.subject]
        except KeyError as exc:
            raise ValueError("unknown market series; lens abstains") from exc
        x = _input(row,group["active_fields"])
        expected = max(0., group["intercept"] + sum((v-m)/s*b for v,m,s,b in zip(
            x,group["means"],group["stddevs"],group["coefficients"],strict=True)))
        return expected,group["residual_scale"]

    def prediction_loss(self, model, rows):
        # Equal weight to markets regardless of missing FX session hours.
        return float(np.mean([median(abs(log1p(row.feature_values[TARGET])-self._predict(model,row)[0])
                                     for row in group) for group in _grouped(rows).values()]))

    def validation_loss(self, model, rows):
        # Predeclared 1% signature hurdle. This is a selection preference,
        # not a claimed monetization of measured runtime costs.
        return self.prediction_loss(model,rows)*self.penalty

    def _score(self, model, row):
        expected, scale = self._predict(model,row)
        if row.feature_values[TARGET] < 0 or row.feature_values[CONTEXT] < 0:
            raise ValueError("realized variability must be nonnegative")
        observed=log1p(row.feature_values[TARGET])
        return max(0.,(observed-expected)/scale)

    def score(self, model, rows):
        return [self._score(model,row) for row in rows]

    def explain(self, model, row):
        expected, scale = self._predict(model,row)
        observed = row.feature_values[TARGET]
        expected_bps = expm1(expected)
        score = self._score(model,row)
        return {"reason": ("Second-half price variability exceeds its historical conditional comparison."
                            if observed>expected_bps else "Second-half variability is at or below comparison."),
                "features": dict(row.feature_values), "feature_references": {TARGET: expected_bps},
                "reference_label": "Expected second-half variability from historically fitted earlier-hour context",
                "reference_details": {"series": row.subject, "model": self.version,
                    "log_expected": expected, "log_residual_scale": scale,
                    "training_rows": model["groups"][row.subject]["training_rows"]},
                "feature_residuals": {TARGET: observed-expected_bps},
                "feature_contributions": {feature: score if feature==TARGET else 0. for feature in FEATURES},
                "contribution_semantics": "All one-sided prediction-error score belongs to observed variability; context features only set its expectation. This is not causal attribution."}

    def fit_diagnostics(self, model):
        return {"model_family": "per-market standardized ridge on log variability" if self.fields else "per-market median log variability",
                "ridge": RIDGE if self.fields else None,
                "selection_penalty_factor": self.penalty,
                "zero_spread_decisions": {series: {"drop_zero_spread_predictors": group["dropped_zero_spread_fields"],
                    "residual_scale": group["residual_scale"]} for series,group in model["groups"].items()},
                "unknown_group_policy": model["unknown_group_policy"]}

    def encode(self, model):
        return model

    def decode(self, payload):
        return dict(payload)


CANDIDATES=(VariabilityCandidate("median-v1",()),
            VariabilityCandidate("context-v1",(CONTEXT,MOVE)),
            VariabilityCandidate("signature-v1",(CONTEXT,MOVE,AREA),1.01))


def observe(event, _state, *, package: FittedLensPackage):
    row = EventWindowFeatures.model_validate(event.attributes["window"])
    if (event.event_time != row.window_end or event.entity_ids != (row.subject,)
            or row.window_end-row.window_start != HOUR
            or row.window_start.minute or row.window_start.second or row.window_start.microsecond
            or row.cohort != row.subject
            or row.event_count != 60 or len(row.supporting_event_ids)!=60
            or len(set(row.supporting_event_ids))!=60):
        raise ValueError("market window event does not match source-bound complete-hour evidence")
    return [package.score([row])[0].as_event()]


def bind(package: FittedLensPackage, registry):
    ref=FunctionRef(function_id=LENS_ID,version=package.version,kind="lens")
    registry.register_many([FunctionSpec(ref,partial(observe,package=package))])
    return ReactionDefinition(reaction_id=LENS_ID,version=package.version,subscriptions=(EVENT_TYPE,),
                              nodes=(ReactionNode(node_id="score",function=ref),))
