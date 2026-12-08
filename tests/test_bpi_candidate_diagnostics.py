"""Staged model comparisons must never alter the serving BPI Lens."""
from datetime import UTC, datetime, timedelta
import copy
import csv
import math

import numpy as np
import pytest
from threadpoolctl import threadpool_limits

from reflex.builder_datasets import _load_example
from reflex.core import build_lens_package
from reflex.core.models.features import EventWindowFeatures
from reflex.review import build_lens_review_report


def _rows(lens, start, count, *, unusual=False):
    result = []
    for i in range(start, start + count):
        peer = i % 2
        variant = i % 7
        at = datetime(2020, 1, 1, tzinfo=UTC) + timedelta(days=i)
        events = float(30 + 25 * peer + variant)
        distinct = float(12 + 4 * peer + variant % 2)
        duration = float(100 + 300 * peer + variant * 8)
        offers = float(1 + peer + variant % 2)
        if unusual and i % 4 == 0:
            duration += 2000
        if unusual and i % 7 == 0:
            offers += 5
        values = (events, duration, distinct, float(4 + 6 * peer + variant % 3), offers, events-distinct)
        result.append(EventWindowFeatures(subject=f"case-{i}", window_start=at,
            window_end=at+timedelta(hours=1), feature_values=dict(zip(lens.FEATURES, values, strict=True)),
            supporting_event_ids=(f"e-{i}",), event_count=1, cohort="completed-application"))
    return result


@pytest.fixture
def example():
    lens = _load_example("lens", "bpi2017")
    diag = _load_example("candidate_diagnostics", "bpi2017")
    fit, sel, cal, hold = (_rows(lens, 0, 80), _rows(lens, 80, 20),
                           _rows(lens, 100, 40), _rows(lens, 140, 28, unusual=True))
    with threadpool_limits(limits=1):
        package = build_lens_package(fit_rows=fit, selection_rows=sel, calibration_rows=cal,
            candidates=lens.CANDIDATES, goal="Review completed process histories", calibration_rate=.1,
            source_fingerprint="test-source", feature_metadata=lens.FEATURE_METADATA)
    assert package.manifest["candidate_version"] == "clustered-v1"
    return lens, diag, package, fit, sel, cal, hold


def test_exact_reference_proxy_and_staged_workload(example):
    lens, diag, package, fit, sel, cal, hold = example
    before = copy.deepcopy(package.manifest)
    with threadpool_limits(limits=1):
        results = diag.compare(package, fit, sel, cal, hold)
    observed = [row.subject for row, obs in zip(hold, package.score(hold), strict=True)
                if obs.value["is_anomaly"]]
    assert results["approved_heldback_review_case_ids"] == observed
    assert results["status"].startswith("staged diagnostics only")
    assert results["approved_package_sha256"] == before["package_sha256"]
    assert package.manifest == before
    by_method = {row["method"]: row for row in results["rows"]}
    assert tuple(by_method) == diag.METHODS
    assert by_method["kmeans"]["heldback_review_case_ids"] == observed
    assert by_method["kmeans"]["calibration_reviews"] == package.manifest["calibration_alert_count"]
    assert by_method["kmeans"]["selection_proxy"] == pytest.approx(package.manifest["selection_loss"])
    assert by_method["isolation_forest"]["selection_metric"] is None
    assert by_method["isolation_forest"]["selection_proxy"] == "Not comparable"
    assert not by_method["isolation_forest"]["peer_profiles"]
    assert by_method["gmm"]["fit_details"]["covariance_type"] == "diag"
    for row in results["rows"]:
        assert math.isfinite(row["threshold"])
        assert row["calibration_reviews"] <= math.ceil(.1 * len(cal))
        assert row["heldback_reviews"] == row["overlap_with_approved"] + row["new_reviews"]
        assert len(observed) == row["overlap_with_approved"] + row["omitted_approved_reviews"]
        assert 0 <= row["seed_agreement_jaccard"] <= 1
        assert row["score_ms_per_case"] <= row["score_p95_ms_per_case"]
        assert row["fit_details"]["numeric_state_bytes_lower_bound"] > 0
        assert sum(group["reviews"] for group in row["heldback_group_counts"]) == row["heldback_reviews"]
        if row["method"] != "isolation_forest":
            assert row["selection_metric"] == diag.METRIC
            assert sum(group["training_cases"] for group in row["peer_profiles"]) == len(fit) + len(sel)
        for role, example in row["examples"].items():
            if not example:
                continue
            assert example["supporting_event_ids"]
            if role == "approved_only":
                assert example["score"] <= row["threshold"]
                assert example["approved_score"] > package.threshold
            else:
                assert example["score"] > row["threshold"]


def test_holdback_cannot_change_training_selection_or_cutoff_and_ties_are_strict(example):
    lens, diag, package, fit, sel, cal, hold = example
    changed = _rows(lens, 140, 28, unusual=False)
    with threadpool_limits(limits=1):
        previous = diag.compare(package, fit, sel, cal, hold)
        new = diag.compare(package, fit, sel, cal, changed)
    for a, b in zip(previous["rows"], new["rows"], strict=True):
        assert (a["selection_proxy"], a["threshold"], a["calibration_reviews"]) == (
                b["selection_proxy"], b["threshold"], b["calibration_reviews"])
    assert previous["approved_heldback_review_case_ids"] != new["approved_heldback_review_case_ids"]
    assert diag._cutoff(np.array([1.0, 1.0, 2.0, 2.0]), .25) == 2.0
    with pytest.raises(ValueError, match="overlap"):
        diag.compare(package, fit, sel, cal, cal)


def test_replay_identity_receipt_rejects_wrong_unflagged_case(tmp_path, example):
    lens, diag, package, fit, sel, cal, hold = example
    cli = _load_example("compare_candidates", "bpi2017")
    with threadpool_limits(limits=1):
        candidate = diag.compare(package, fit, sel, cal, hold)
    obs = package.score(hold)
    report = build_lens_review_report(package, obs)
    rows = [{"case_id": row.subject, "is_anomaly": item.value["is_anomaly"]}
            for row, item in zip(hold, obs, strict=True)]
    path = tmp_path / "case-scores.csv"
    def write():
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=("case_id", "is_anomaly"))
            writer.writeheader(); writer.writerows(rows)
    write()
    cli._check_replay(report, candidate, path)
    next(row for row in rows if not row["is_anomaly"])["case_id"] = "wrong-unflagged-case"
    write()
    with pytest.raises(ValueError, match="flags differ"):
        cli._check_replay(report, candidate, path)
