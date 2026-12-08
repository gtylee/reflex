"""Staged BPI feature ablation: separate scoring and reference assignment axes.

All reference candidates are assessed on one common five-coordinate distance,
with the redundant event total omitted, irrespective of their own score shape.
Nothing here changes the fitted package, approved flags or BAU runtime.
"""
from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter
from typing import Any

import numpy as np
from sklearn.cluster import KMeans
from sklearn.mixture import GaussianMixture

from candidate_diagnostics import (_assert_splits, _case_ids_digest, _cutoff, _group_rows,
                                   _raw_matrix, _jaccard, FIT_SEED)
from lens import FEATURES, ZERO_SPREAD_SCALES, _robust_stats

TOTAL = FEATURES.index("event_count")
DURATION = FEATURES.index("duration_hours")
DISTINCT = FEATURES.index("activity_count")
REPEATED = FEATURES.index("rework_count")
ALL = tuple(range(len(FEATURES)))
FIVE = tuple(index for index in ALL if index != TOTAL)
NO_DURATION = tuple(index for index in FIVE if index != DURATION)
COMMON_METRIC = "median mean absolute normalized distance on the same five nonredundant coordinates"


@dataclass(frozen=True)
class Approach:
    key: str
    label: str
    family: str
    assign: tuple[int, ...]
    score: tuple[int, ...]


APPROACHES = (
    Approach("pooled5", "Pooled reference, five features", "pooled", (), FIVE),
    Approach("kmeans6", "Serving K-means, six features", "kmeans", ALL, ALL),
    Approach("kmeans5", "K-means, drop redundant total", "kmeans", FIVE, FIVE),
    Approach("gmm6", "Gaussian mixture, six features", "gmm", ALL, ALL),
    Approach("gmm5", "Gaussian mixture, drop redundant total", "gmm", FIVE, FIVE),
    Approach("duration_blind", "K-means, duration excluded from grouping", "kmeans", NO_DURATION, FIVE),
)


@dataclass(frozen=True)
class References:
    approach: Approach
    centers: np.ndarray
    scales: np.ndarray
    reference_values: np.ndarray  # normalized full six coordinates, including derived totals
    mixture: Any = None

    def assign(self, values: np.ndarray) -> np.ndarray:
        columns = self.approach.assign
        if not columns:
            return np.zeros(len(values), dtype=int)
        if self.mixture is not None:
            return self.mixture.predict(values[:, columns])
        distance = np.mean(np.abs(values[:, None, columns] - self.reference_values[None, :, columns]), axis=2)
        return np.argmin(distance, axis=1)

    def residuals(self, raw: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        values = (raw - self.centers) / self.scales
        group = self.assign(values)
        reference = self.reference_values[group]
        return np.abs(values - reference), group, self.centers + reference * self.scales


def _fit(approach: Approach, rows) -> References:
    centers, scales, _ = _robust_stats(rows, ZERO_SPREAD_SCALES)
    centers, scales = np.asarray(centers), np.asarray(scales)
    values = (_raw_matrix(rows) - centers) / scales
    if approach.family == "pooled":
        refs = np.zeros((1, len(FEATURES)))
        return References(approach, centers, scales, refs)
    peers = min(4, max(2, len(rows) // 1000))
    coordinates = values[:, approach.assign]
    mixture = None
    if approach.family == "gmm":
        mixture = GaussianMixture(n_components=peers, covariance_type="diag", reg_covar=1e-6,
                                  n_init=5, max_iter=200, random_state=FIT_SEED).fit(coordinates)
        if not mixture.converged_:
            raise ValueError(f"{approach.key} did not converge")
        means = mixture.means_
    else:
        means = KMeans(n_clusters=peers, n_init=10, random_state=FIT_SEED).fit(coordinates).cluster_centers_
    refs = np.zeros((peers, len(FEATURES)))
    refs[:, approach.assign] = means
    # Only this group's training cases contribute the duration reference. The
    # observed case duration cannot decide which group it joins at scoring time.
    if DURATION not in approach.assign:
        model = References(approach, centers, scales, refs, mixture)
        groups = model.assign(values)
        if len(np.unique(groups)) != peers:
            raise ValueError("duration-blind fitted reference has an empty assigned group")
        for group in range(peers):
            refs[group, DURATION] = np.mean(values[groups == group, DURATION])
    if TOTAL not in approach.assign:
        # A total reference is still useful for the audit, but never a second
        # score contribution: distinct categories plus repeated occurrences.
        raw_refs = centers + refs * scales
        raw_refs[:, TOTAL] = raw_refs[:, DISTINCT] + raw_refs[:, REPEATED]
        refs[:, TOTAL] = (raw_refs[:, TOTAL] - centers[TOTAL]) / scales[TOTAL]
    return References(approach, centers, scales, refs, mixture)


def _score(model: References, raw: np.ndarray):
    residuals, group, refs = model.residuals(raw)
    return np.mean(residuals[:, model.approach.score], axis=1), group, refs, residuals


def _approved(package) -> References:
    if package.manifest["candidate_version"] != "clustered-v1":
        raise ValueError("feature ablation requires the serving BPI K-means artifact")
    model = package.model
    return References(next(a for a in APPROACHES if a.key == "kmeans6"),
                      np.asarray(model["centers"]), np.asarray(model["scales"]),
                      np.asarray(model["cluster_centers"]))


def _case_example(mask, raw, holdback, current_score, approved_score, reference, old_ref):
    eligible = np.flatnonzero(mask)
    if not len(eligible):
        return None
    # Choose the actual longest disagreement, not an invented representative.
    index = int(eligible[np.argmax(raw[eligible, DURATION])])
    row = holdback[index]
    return {"case_id": row.subject, "features": dict(row.feature_values),
            "completion_time": row.window_end.isoformat(),
            "candidate_score": float(current_score[index]), "approved_score": float(approved_score[index]),
            "candidate_duration_reference_hours": float(reference[index,DURATION]),
            "approved_duration_reference_hours": float(old_ref[index,DURATION]),
            "supporting_event_ids": list(row.supporting_event_ids)}


def _assignment_only_diagnostic(serving, raw, holdback, long_cases, approved_flags):
    """Hold the serving centres fixed and omit only duration from assignment.

    This is not another calibrated detector. It isolates the mathematical
    feedback by which a case can choose a reference for its own duration.
    """
    values = (raw - serving.centers) / serving.scales
    actual = serving.assign(values)
    other = tuple(index for index in ALL if index != DURATION)
    distances = np.mean(np.abs(values[:, None, other] - serving.reference_values[None, :, other]), axis=2)
    count_only = np.argmin(distances, axis=1)
    duration_refs = serving.centers[DURATION] + serving.reference_values[:, DURATION] * serving.scales[DURATION]
    actual_reference = duration_refs[actual]
    alternate_reference = duration_refs[count_only]
    actual_gap = np.abs(raw[:, DURATION] - actual_reference)
    alternate_gap = np.abs(raw[:, DURATION] - alternate_reference)
    changed = long_cases & (actual != count_only)
    softened = changed & (actual_gap < alternate_gap)
    candidates = np.flatnonzero(softened & ~approved_flags)
    example = None
    if len(candidates):
        index = int(candidates[np.argmax((alternate_gap-actual_gap)[candidates])])
        row = holdback[index]
        example = {"case_id": row.subject, "feature_values": dict(row.feature_values),
                   "actual_duration_hours": float(raw[index,DURATION]),
                   "assigned_reference_hours": float(actual_reference[index]),
                   "reference_without_duration_in_assignment_hours": float(alternate_reference[index]),
                   "approved_flagged": False, "supporting_event_ids": list(row.supporting_event_ids)}
    return {"method": "same serving centres and all five other measurements; omit duration only from nearest-centre assignment",
            "long_cases": int(np.count_nonzero(long_cases)),
            "long_cases_switching_group": int(np.count_nonzero(changed)),
            "long_cases_with_smaller_duration_gap_when_duration_assigns_group": int(np.count_nonzero(softened)),
            "unflagged_example_with_largest_gap_reduction": example,
            "limitation": "Counterfactual assignment diagnostic only. No alternative cutoff, claim of error, or independent group semantics."}


def _context_availability(profile):
    counts = profile.get("trace_field_counts", {})
    fields = {name: int(counts[name]) for name in ("ApplicationType", "LoanGoal", "RequestedAmount") if name in counts}
    return {"available_archive_trace_fields": fields,
            "status": "not used for context assignment",
            "reason": "These archive trace attributes have no attribute-level availability timestamp. Presence and field names do not establish that a value was recorded, immutable or known at the relevant pre-process decision time. No independent context or outcome labels are inferred from them. Duration-blind groups still use completed-case counts, not pre-known business categories."}


def compare_ablation(package, fit, selection, calibration, holdback, *, ontology_profile=None):
    """Return alternative review evidence, with strict feature/temporal lineage."""
    _assert_splits(package, fit, selection, calibration, holdback)
    fit, selection, calibration, holdback = map(tuple, (fit, selection, calibration, holdback))
    training = fit + selection
    matrices = tuple(_raw_matrix(rows) for rows in (fit, selection, calibration, holdback))
    dependency = np.concatenate([raw[:, TOTAL] - raw[:, DISTINCT] - raw[:, REPEATED] for raw in matrices])
    if not np.all(dependency == 0):
        raise ValueError("feature ablation assumes event_count = activity_count + rework_count; source did not satisfy it")
    _, sel_raw, cal_raw, hold_raw = matrices
    # Define the descriptive long-duration cohort *before* held-back scoring.
    # This is a workload slice, not an anomaly label or tuned review rule.
    long_threshold = float(np.quantile(cal_raw[:, DURATION], .90, method="higher"))
    long_cases = hold_raw[:, DURATION] > long_threshold
    rate = float(package.manifest["calibration_rate"])
    serving = _approved(package)
    old_cal, _, _, _ = _score(serving, cal_raw)
    old_score, _, old_ref, _ = _score(serving, hold_raw)
    old_flags = old_score > package.threshold
    if (not np.isclose(_cutoff(old_cal, rate), package.threshold, rtol=1e-12, atol=1e-12)
        or int(np.count_nonzero(old_cal > package.threshold)) != package.manifest["calibration_alert_count"]):
        raise ValueError("approved calibration does not reproduce")
    assignment_test = _assignment_only_diagnostic(serving, hold_raw, holdback, long_cases, old_flags)
    records = []
    for approach in APPROACHES:
        initial = _fit(approach, fit)
        # Every candidate uses the exact same axes/scales for this proxy,
        # including original six-axis grouping/score. Lower is closer to its
        # assigned reference on ordinary selection cases, not better detection.
        residuals, _, _ = initial.residuals(sel_raw)
        common = float(np.median(np.mean(residuals[:, FIVE], axis=1)))
        own_selection = float(np.median(np.mean(residuals[:, approach.score], axis=1)))
        start = perf_counter()
        final = _fit(approach, training)
        fit_seconds = perf_counter() - start
        if approach.key == "kmeans6":
            if not (np.allclose(_score(final, cal_raw)[0], old_cal, rtol=1e-9, atol=1e-9)
                    and np.allclose(_score(final, hold_raw)[0], old_score, rtol=1e-9, atol=1e-9)):
                raise ValueError("original K-means refit no longer matches serving package")
            final = serving
        cal_score, cg, _, _ = _score(final, cal_raw)
        hold_score, hg, ref, errors = _score(final, hold_raw)
        threshold = package.threshold if approach.key == "kmeans6" else _cutoff(cal_score, rate)
        cal_flags, flags = cal_score > threshold, hold_score > threshold
        overlap = int(np.count_nonzero(flags & old_flags))
        new = int(np.count_nonzero(flags & ~old_flags))
        omitted = int(np.count_nonzero(old_flags & ~flags))
        long_count = int(np.count_nonzero(flags & long_cases))
        group_method = "gmm" if approach.family == "gmm" else ("kmeans" if approach.family == "kmeans" else "pooled")
        note = (f"Group on {len(approach.assign)} measurements; score {len(approach.score)}. "
                f"{new} new, {omitted} existing reviews omitted. "
                f"{long_count} of {int(np.count_nonzero(long_cases))} long-duration cases marked.")
        if approach.key == "duration_blind":
            note += " Duration remains a scored measurement but cannot pick its own group."
        records.append({"key": approach.key, "label": approach.label, "selection_proxy": common,
                        "selection_metric": COMMON_METRIC, "own_selection_score_not_comparable_across_dimensions": own_selection,
                        "assignment_features": [FEATURES[i] for i in approach.assign],
                        "scoring_features": [FEATURES[i] for i in approach.score],
                        "calibration_reviews": int(np.count_nonzero(cal_flags)), "calibration_cases": len(calibration),
                        "heldback_reviews": int(np.count_nonzero(flags)), "heldback_cases": len(holdback),
                        "overlap_with_approved": overlap, "new_reviews": new, "omitted_approved_reviews": omitted,
                        "jaccard_with_approved": _jaccard(flags, old_flags), "fit_seconds": fit_seconds,
                        "note": note, "threshold": threshold,
                        "calibration_group_counts": _group_rows(cg, cal_flags, group_method),
                        "heldback_group_counts": _group_rows(hg, flags, group_method),
                        "long_duration_reviews": long_count,
                        "median_long_case_normalized_duration_gap": (float(np.median(errors[long_cases, DURATION])) if np.any(long_cases) else None),
                        "new_review_example": _case_example(flags & ~old_flags, hold_raw, holdback, hold_score, old_score, ref, old_ref),
                        "omitted_review_example": _case_example(~flags & old_flags, hold_raw, holdback, hold_score, old_score, ref, old_ref),
                        "heldback_review_case_ids": [row.subject for row, flag in zip(holdback, flags, strict=True) if flag]})
    by_key = {row["key"]: row for row in records}
    original, reduced, blind = (by_key[key] for key in ("kmeans6", "kmeans5", "duration_blind"))
    self_condition = (f" Holding the existing centres fixed, {assignment_test['long_cases_with_smaller_duration_gap_when_duration_assigns_group']:,} "
                      f"of {assignment_test['long_cases']:,} long-duration cases have a smaller time gap because duration itself helped choose the group.")
    example = assignment_test["unflagged_example_with_largest_gap_reduction"]
    if example:
        self_condition += (f" One unflagged case took {example['actual_duration_hours']/24:.1f} days, compared with "
                           f"{example['assigned_reference_hours']/24:.1f} days in its chosen group versus "
                           f"{example['reference_without_duration_in_assignment_hours']/24:.1f} days when duration was not allowed to pick the group.")
    summary = (f"The total number of events equals distinct step types plus repeated events in all {len(dependency):,} cases. "
               "Counting all three gives the same underlying count family three of six score positions. "
               f"Dropping the total changes K-means to {reduced['heldback_reviews']:,} reviews ({reduced['overlap_with_approved']:,} also approved), "
               f"versus {original['heldback_reviews']:,} originally. The selection measure below is evaluated on the same five coordinates for every row; "
               "each candidate's actual calibrated score keeps its own stated dimension. "
               f"Excluding duration from grouping gives {blind['heldback_reviews']:,} reviews ({blind['overlap_with_approved']:,} also approved). "
               "This tests whether an unusually long case can move itself into a slower reference group." + self_condition + " "
               "The archive has trace-level application attributes but no evidence of when they first became known; they are not used as independent group context. "
               "These are disagreements for review, not precision estimates or a recommendation to automatically switch.")
    return {"format": "bpi2017.feature-ablation.v1", "status": "staged only; serving package and BAU unchanged",
            "approved_package_sha256": package.manifest["package_sha256"],
            "source_fingerprint": package.manifest["source_fingerprint"], "summary": summary,
            "dependency": {"equation": "event_count = activity_count + rework_count", "cases_checked": len(dependency),
                           "maximum_absolute_residual": float(np.max(np.abs(dependency))),
                           "original_count_family_feature_share": 3/6, "reduced_count_family_feature_share": 2/5,
                           "limitation": "Removing the exact algebraic dependency does not establish statistical independence of the five remaining variables."},
            "common_selection_metric": COMMON_METRIC, "common_features": [FEATURES[i] for i in FIVE],
            "context_availability": _context_availability(ontology_profile or {}),
            "assignment_only_diagnostic": assignment_test,
            "long_duration_cohort": {"definition": "duration greater than the 90th percentile of calibration-case duration; descriptive cohort, not anomaly labels",
                                     "threshold_hours": long_threshold, "heldback_cases": int(np.count_nonzero(long_cases))},
            "calibration_comparator": ">", "calibration_rate": rate,
            "splits": {name: {"cases": len(rows), "first_completion": min(r.window_end for r in rows).isoformat(),
                             "last_completion": max(r.window_end for r in rows).isoformat()}
                       for name, rows in (("fit", fit), ("selection", selection), ("calibration", calibration), ("heldback", holdback))},
            "approved_heldback_review_case_ids": [row.subject for row, flag in zip(holdback, old_flags, strict=True) if flag],
            "heldback_case_ids_sha256": _case_ids_digest(row.subject for row in holdback), "rows": records}
