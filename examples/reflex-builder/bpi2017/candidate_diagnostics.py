"""Staged model experiments on completed application profiles, not serving Lenses.

All candidates see the same six eligible process features and chronological
blocks. Only reference models have a common reconstruction-error proxy.
An Isolation Forest score measures isolation, not reconstruction error.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
from hashlib import sha256
from time import perf_counter
from typing import Any

import numpy as np
from sklearn.cluster import KMeans
from sklearn.ensemble import IsolationForest
from sklearn.mixture import GaussianMixture

from lens import FEATURES, ZERO_SPREAD_SCALES, _robust_stats
from reflex.core.models.features import EventWindowFeatures

METHODS = ("pooled", "kmeans", "gmm", "isolation_forest")
LABELS = {"pooled": "One pooled reference", "kmeans": "K-means peer references (serving)",
          "gmm": "Gaussian mixture peer references", "isolation_forest": "Isolation Forest"}
METRIC = "median_normalized_reconstruction_error"
FIT_SEED = 17
STABILITY_SEED = 43


@dataclass(frozen=True)
class _Fitted:
    method: str
    centers: np.ndarray
    scales: np.ndarray
    model: Any
    details: Mapping[str, Any]


def _raw_matrix(rows: Sequence[EventWindowFeatures]) -> np.ndarray:
    return np.asarray([[row.feature_values[name] for name in FEATURES] for row in rows], dtype=float)


def _fit(method: str, rows: Sequence[EventWindowFeatures], seed: int) -> _Fitted:
    centers, scales, decisions = _robust_stats(rows, ZERO_SPREAD_SCALES)
    centers, scales = np.asarray(centers), np.asarray(scales)
    values = (_raw_matrix(rows) - centers) / scales
    details: dict[str, Any] = {"feature_scale_decisions": decisions, "seed": seed}
    peers = min(4, max(2, len(rows) // 1000))
    if method == "pooled":
        model = np.zeros((1, len(FEATURES)))
        details.update(peer_count=1, fitted_parameter_count=2 * len(FEATURES))
    elif method == "kmeans":
        model = KMeans(n_clusters=peers, n_init=10, random_state=seed).fit(values).cluster_centers_
        details.update(peer_count=peers, n_init=10, fitted_parameter_count=(2 + peers) * len(FEATURES))
    elif method == "gmm":
        # Rework is count minus distinct activities. A full covariance is
        # singular on that exact relation, so use diagonal mixture covariance
        # and a documented positive variance floor in scaled units.
        model = GaussianMixture(n_components=peers, covariance_type="diag", reg_covar=1e-6,
                                n_init=5, max_iter=200, random_state=seed).fit(values)
        if not model.converged_:
            raise ValueError("staged Gaussian mixture did not converge")
        details.update(peer_count=peers, covariance_type="diag", reg_covar=1e-6,
                       n_init=5, max_iter=200, fitted_parameter_count=2 * len(FEATURES) + peers * (2 * len(FEATURES) + 1))
    elif method == "isolation_forest":
        model = IsolationForest(n_estimators=128, max_samples=min(256, len(rows)),
                                contamination="auto", random_state=seed, n_jobs=1).fit(values)
        details.update(trees=len(model.estimators_), sample_size=model.max_samples_,
                       tree_nodes=sum(est.tree_.node_count for est in model.estimators_))
    else:
        raise ValueError(f"unknown BPI diagnostic method {method!r}")
    if method == "gmm":
        arrays = (model.means_, model.weights_, model.covariances_, model.precisions_cholesky_)
    elif method == "isolation_forest":
        arrays = tuple(array for tree in model.estimators_ for array in
                       (tree.tree_.children_left, tree.tree_.children_right, tree.tree_.feature,
                        tree.tree_.threshold, tree.tree_.n_node_samples))
    else:
        arrays = (model,) if method == "kmeans" else ()
    details["numeric_state_bytes_lower_bound"] = int(centers.nbytes + scales.nbytes +
                                                       sum(array.nbytes for array in arrays))
    return _Fitted(method, centers, scales, model, details)


def _approved_fit(package) -> _Fitted:
    model = package.model
    if package.manifest["candidate_version"] != "clustered-v1":
        raise ValueError("comparison requires the demonstrated K-means package")
    return _Fitted("kmeans", np.asarray(model["centers"]), np.asarray(model["scales"]),
                   np.asarray(model["cluster_centers"]), {})


def _score(fitted: _Fitted, raw: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Same normalized absolute reconstruction metric for reference candidates."""
    values = (raw - fitted.centers) / fitted.scales
    if fitted.method == "isolation_forest":
        return -fitted.model.score_samples(values), np.zeros(len(values), dtype=int)
    if fitted.method == "gmm":
        # Assign by maximal component posterior, then use the actual chosen
        # mean as a peer reference. Do not rank GMM log likelihood against L1.
        group = fitted.model.predict(values)
        refs = fitted.model.means_[group]
    else:
        # Same L1 peer assignment used by the frozen BPI candidate (not the
        # training K-means Euclidean assignment).
        distances = np.mean(np.abs(values[:, None, :] - fitted.model[None, :, :]), axis=2)
        group = np.argmin(distances, axis=1)
        refs = fitted.model[group]
    return np.mean(np.abs(values - refs), axis=1), group


def _cutoff(scores: np.ndarray, rate: float) -> float:
    return float(np.quantile(scores, 1 - rate, method="higher"))


def _jaccard(a: np.ndarray, b: np.ndarray) -> float:
    union = int(np.count_nonzero(a | b))
    return float(np.count_nonzero(a & b)) / union if union else 1.0


def _group_rows(groups: np.ndarray, flags: np.ndarray, method: str) -> list[dict[str, Any]]:
    return [{"group": f"component-{group + 1}" if method == "gmm" else
             (f"cluster-{group + 1}" if method == "kmeans" else "all"),
             "cases": int(np.count_nonzero(groups == group)),
             "reviews": int(np.count_nonzero(flags & (groups == group))),
             "review_rate": float(np.mean(flags[groups == group]))}
            for group in np.unique(groups)]


def _peer_profiles(fitted: _Fitted, training: np.ndarray) -> list[dict[str, Any]]:
    """Actual learned reference summaries, not invented business classes."""
    if fitted.method == "isolation_forest":
        return []
    _, groups = _score(fitted, training)
    means = fitted.model.means_ if fitted.method == "gmm" else fitted.model
    return [{"group": f"component-{i+1}" if fitted.method == "gmm" else
             (f"cluster-{i+1}" if fitted.method == "kmeans" else "all"),
             "training_cases": int(np.count_nonzero(groups == i)),
             "reference_values": dict(zip(FEATURES, (fitted.centers + mean * fitted.scales).tolist(), strict=True))}
            for i, mean in enumerate(means)]


def _score_cost(fitted: _Fitted, heldback: np.ndarray) -> dict[str, float]:
    """Numeric scoring only; all methods use the same raw vectors/thread limit."""
    durations = []
    for _ in range(3):
        start = perf_counter()
        _score(fitted, heldback)
        durations.append(perf_counter() - start)
    batch_seconds = float(np.median(durations))
    samples = np.linspace(0, len(heldback) - 1, min(64, len(heldback)), dtype=int)
    latencies = []
    for index in samples:
        start = perf_counter()
        _score(fitted, heldback[index:index + 1])
        latencies.append(1000 * (perf_counter() - start))
    return {"batch_scoring_seconds": batch_seconds,
            "batch_cases_per_second": len(heldback) / max(batch_seconds, 1e-12),
            "score_ms_per_case": float(np.median(latencies)),
            "score_p95_ms_per_case": float(np.quantile(latencies, .95))}


def _example(mask: np.ndarray, scores: np.ndarray, approved: np.ndarray,
             rows: Sequence[EventWindowFeatures], *, rank_by_approved: bool = False) -> dict[str, Any] | None:
    candidates = np.flatnonzero(mask)
    if not len(candidates):
        return None
    ranking = approved if rank_by_approved else scores
    index = int(candidates[np.argmax(ranking[candidates])])
    row = rows[index]
    return {"case_id": row.subject, "completion_time": row.window_end.isoformat(),
            "features": dict(row.feature_values), "score": float(scores[index]),
            "approved_score": float(approved[index]),
            "supporting_event_ids": list(row.supporting_event_ids)}


def _assert_splits(package, fit, selection, calibration, holdback) -> None:
    blocks = (fit, selection, calibration, holdback)
    last = None
    ids = set()
    for block in blocks:
        if not block:
            raise ValueError("all chronological diagnostic blocks must be nonempty")
        start = min(row.window_end for row in block)
        if last is not None and start <= last:
            raise ValueError("diagnostic completion-time blocks overlap or split a timestamp tie")
        last = max(row.window_end for row in block)
        for row in block:
            if row.subject in ids or tuple(row.feature_values) != FEATURES:
                raise ValueError("duplicate diagnostic case or incorrect feature schema")
            ids.add(row.subject)
    for name, rows in zip(("fit", "selection", "calibration"), blocks[:3], strict=True):
        if (len(rows) != package.manifest[f"{name}_row_count"] or
            min(row.window_start for row in rows).isoformat() != package.manifest[f"{name}_start"] or
            max(row.window_end for row in rows).isoformat() != package.manifest[f"{name}_end"]):
            raise ValueError(f"{name} diagnostic block differs from the saved package")


def compare(package, fit, selection, calibration, holdback) -> dict[str, Any]:
    """Fit all staged methods on the identical earlier blocks; never refit serving state."""
    _assert_splits(package, fit, selection, calibration, holdback)
    rate = float(package.manifest["calibration_rate"])
    fit, selection, calibration, holdback = map(tuple, (fit, selection, calibration, holdback))
    training = fit + selection
    train_raw, sel_raw, cal_raw, hold_raw = map(_raw_matrix, (training, selection, calibration, holdback))
    approved = _approved_fit(package)
    approved_cal, _ = _score(approved, cal_raw)
    approved_scores, _ = _score(approved, hold_raw)
    approved_flags = approved_scores > package.threshold
    approved_ids = [row.subject for row, flag in zip(holdback, approved_flags, strict=True) if flag]
    if (not math.isclose(_cutoff(approved_cal, rate), package.threshold, rel_tol=1e-12, abs_tol=1e-12)
        or int(np.count_nonzero(approved_cal > package.threshold)) != package.manifest["calibration_alert_count"]):
        raise ValueError("saved K-means calibration does not reconcile to the same cases")
    prior_losses = {row["candidate_ref"]: row["loss"] for row in package.manifest["candidate_selection"]}
    result = []
    for method in METHODS:
        # The reference proxy uses the earlier fit only, exactly as the
        # original selection. Isolation Forest has no comparable proxy.
        proxy = None
        if method != "isolation_forest":
            initial = _fit(method, fit, FIT_SEED)
            proxy = float(np.median(_score(initial, sel_raw)[0]))
            if method in {"pooled", "kmeans"}:
                version = "pooled-v1" if method == "pooled" else "clustered-v1"
                ref = f"{package.lens_id}@{version}"
                if ref in prior_losses and not math.isclose(proxy, prior_losses[ref], rel_tol=1e-9, abs_tol=1e-9):
                    raise ValueError(f"{method} selection loss differs from saved package")
        start = perf_counter()
        fitted = _fit(method, training, FIT_SEED)
        fit_seconds = perf_counter() - start
        # Score the actual approved artifact, not merely a stochastic refit.
        # Refit is used only to measure cost and verify reproduction.
        if method == "kmeans":
            refit_cal, _ = _score(fitted, cal_raw)
            refit_hold, _ = _score(fitted, hold_raw)
            if (not np.allclose(refit_cal, approved_cal, rtol=1e-9, atol=1e-9)
                or not np.allclose(refit_hold, approved_scores, rtol=1e-9, atol=1e-9)):
                raise ValueError("same-seed K-means refit fails to reproduce the saved package")
            evaluation = approved
        else:
            evaluation = fitted
        cal_scores, cal_groups = _score(evaluation, cal_raw)
        hold_scores, hold_groups = _score(evaluation, hold_raw)
        if not np.isfinite(cal_scores).all() or not np.isfinite(hold_scores).all():
            raise ValueError(f"nonfinite {method} diagnostic score")
        threshold = package.threshold if method == "kmeans" else _cutoff(cal_scores, rate)
        cal_flags, flags = cal_scores > threshold, hold_scores > threshold
        # Same fit data and cutoff procedure, different predeclared seed.
        # This checks sensitivity of review sets, not detection accuracy.
        alternative = _fit(method, training, STABILITY_SEED)
        seed_cutoff = _cutoff(_score(alternative, cal_raw)[0], rate)
        alternate_flags = _score(alternative, hold_raw)[0] > seed_cutoff
        overlap = int(np.count_nonzero(flags & approved_flags))
        unique = int(np.count_nonzero(flags & ~approved_flags))
        known = int(np.count_nonzero(approved_flags & ~flags))
        stability = _jaccard(flags, alternate_flags)
        cost = _score_cost(evaluation, hold_raw)
        cal_group_rows = _group_rows(cal_groups, cal_flags, method)
        hold_group_rows = _group_rows(hold_groups, flags, method)
        examples = {"also_marked_by_approved": _example(flags & approved_flags, hold_scores, approved_scores, holdback),
                    "new_review_only": _example(flags & ~approved_flags, hold_scores, approved_scores, holdback),
                    "approved_only": _example(approved_flags & ~flags, hold_scores, approved_scores, holdback, rank_by_approved=True)}
        note = (f"{unique} reviews not marked by the serving rule; {known} serving reviews omitted. "
                f"Two-seed review-set agreement: {stability:.0%}. "
                f"Single-case p95: {cost['score_p95_ms_per_case']:.3f} ms.")
        if method in {"kmeans", "gmm"} and hold_group_rows:
            concentration = max(hold_group_rows, key=lambda row: row["reviews"])
            note += (f" Largest review group: {concentration['reviews']:,} of {int(np.count_nonzero(flags)):,} "
                     f"reviews, from {concentration['cases']:,} applications.")
        if method == "isolation_forest":
            note = "Different isolation score; reconstruction comparison not applicable. " + note
        if examples["new_review_only"]:
            features = examples["new_review_only"]["features"]
            note += (f" A newly marked example: {features['duration_hours']/24:.1f} days, "
                     f"{features['event_count']:.0f} recorded steps and {features['offer_count']:.0f} offers.")
        result.append({"method": method, "label": LABELS[method],
            "selection_proxy": proxy if proxy is not None else "Not comparable",
            "selection_metric": METRIC if proxy is not None else None,
            "calibration_reviews": int(np.count_nonzero(cal_flags)), "calibration_cases": len(calibration),
            "heldback_reviews": int(np.count_nonzero(flags)), "heldback_cases": len(holdback),
            "overlap_with_approved": overlap, "new_reviews": unique, "omitted_approved_reviews": known,
            "jaccard_with_approved": _jaccard(flags, approved_flags), "seed_agreement_jaccard": stability,
            "threshold": threshold, "fit_seconds": fit_seconds, **cost, "note": note,
            "fit_details": dict(fitted.details),
            "calibration_group_counts": cal_group_rows,
            "heldback_group_counts": hold_group_rows,
            "peer_profiles": _peer_profiles(evaluation, train_raw), "examples": examples,
            "heldback_review_case_ids": [row.subject for row, flag in zip(holdback, flags, strict=True) if flag]})
    by_method = {row["method"]: row for row in result}
    pooled, km, gmm, forest = (by_method[name] for name in METHODS)
    delta = (km["selection_proxy"] - gmm["selection_proxy"]) / km["selection_proxy"] if km["selection_proxy"] else 0.0
    relationship = (f"{delta:.1%} lower" if delta >= 0 else f"{-delta:.1%} higher")
    pooled_lift = (pooled["selection_proxy"] - km["selection_proxy"]) / pooled["selection_proxy"] if pooled["selection_proxy"] else 0.0
    gmm_concentration = max(gmm["heldback_group_counts"], key=lambda row: row["reviews"])
    summary = (f"Keep the existing K-means rule for this demonstration. Its median normalized reference "
               f"distance was {pooled_lift:.1%} lower than one pooled reference on the selection block. "
               f"Gaussian mixture had {relationship} reconstruction error than K-means but was slower to score, "
               f"changed which applications would be reviewed ({gmm['new_reviews']:,} new; "
               f"{gmm['omitted_approved_reviews']:,} omitted) and concentrated {gmm_concentration['reviews']:,} "
               f"of its {gmm['heldback_reviews']:,} reviews in one comparison group. "
               f"Isolation Forest marked {forest['heldback_reviews']:,} ({forest['overlap_with_approved']:,} also marked). "
               "These are different review leads, not verified additional problems. The source has no independent "
               "anomaly labels; review the disagreements before proposing a replacement.")
    return {"format": "bpi2017.staged-candidate-diagnostics.v1", "summary": summary,
            "status": "staged diagnostics only; serving package and BAU unchanged",
            "approved_package_sha256": package.manifest["package_sha256"],
            "source_fingerprint": package.manifest["source_fingerprint"],
            "splits": {name: {"cases": len(rows), "first_completion": min(r.window_end for r in rows).isoformat(),
                             "last_completion": max(r.window_end for r in rows).isoformat()}
                       for name, rows in (("fit", fit), ("selection", selection), ("calibration", calibration), ("heldback", holdback))},
            "selection_metric": METRIC, "target_review_rate": rate, "calibration_comparator": ">",
            "cost_scope": "Measured refit on combined training cases, median of three batch numeric score passes, "
                          "and median/p95 over up to 64 individual already-built feature rows. "
                          "One numeric thread; excludes XES parsing, feature construction, evidence/explanation and runtime overhead.",
            "stability_scope": "Jaccard index of held-back review sets after refitting on identical training rows "
                               "with fixed seeds 17 and 43, independently calibrating on the same calibration rows. "
                               "No label-based accuracy claim.",
            "numeric_state_scope": "Lower bound for fitted numeric arrays only; excludes estimator object and runtime overhead. "
                                   "Reference candidate state is independent of the number of cases once fitted.",
            "rows": result, "approved_heldback_review_case_ids": approved_ids,
            "heldback_case_ids_sha256": _case_ids_digest(row.subject for row in holdback)}


def _case_ids_digest(ids) -> str:
    # IDs in this example are archive-defined strings. The delimiter is a
    # byte-level framing guard: encode canonical JSON, not joined raw text.
    import json
    return sha256(json.dumps(sorted(ids), ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()

