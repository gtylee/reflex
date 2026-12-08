"""BPI example uses the same reusable attribution and reporting contracts."""

from datetime import UTC, datetime, timedelta
import json
import math

import pytest

from reflex.builder_datasets import _load_example
from reflex.core import build_lens_package, load_lens_package
from reflex.core.models.features import EventWindowFeatures
from reflex.review import build_lens_review_report
from reflex.review_html import render_lens_review_html


def _rows(module, start, count, *, unusual=False):
    rows = []
    for i in range(start, start + count):
        at = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=i)
        variant = i % 3
        peer = i % 2
        vals = [10 + 20 * peer + variant, 24 + 200 * peer + variant * 2,
                6 + 4 * peer + variant, 2 + 3 * peer + variant,
                1, 4 + 16 * peer]
        if unusual:
            vals[1 if peer else 5] += 2000
        rows.append(EventWindowFeatures(
            subject=f"case-{i}", window_start=at, window_end=at + timedelta(hours=1),
            feature_values=dict(zip(module.FEATURES, map(float, vals), strict=True)),
            supporting_event_ids=(f"source-{i}",), event_count=1,
            cohort="all-completed-applications"))
    return rows


def test_actual_bpi_candidate_exact_contributions_group_diagnostics_and_dashboard(tmp_path):
    lens = _load_example("lens", "bpi2017")
    candidate = lens.ProcessProfileCandidate(clusters=2, zero_spread_scales=lens.ZERO_SPREAD_SCALES)
    fit, selection, cal = (_rows(lens, 0, 60), _rows(lens, 60, 20), _rows(lens, 80, 60))
    package = build_lens_package(
        fit_rows=fit, selection_rows=selection, calibration_rows=cal, candidates=(candidate,),
        goal="Review completed case process profiles", feature_metadata=lens.FEATURE_METADATA,
        calibration_rate=.1)
    manifest = package.manifest
    assert manifest["calibration_group_source"] == "candidate_review_group"
    assert len(manifest["calibration_group_diagnostics"]) == 2
    assert sum(row["row_count"] for row in manifest["calibration_group_diagnostics"]) == len(cal)
    scales = manifest["fit_diagnostics"]["feature_scale_decisions"]
    assert scales["offer_count"]["robust_spread"] == 0
    assert scales["offer_count"]["decision"] == "fixed_domain_scale"

    path = package.save(tmp_path / "case-lens.json")
    frozen = load_lens_package(path, (candidate,))
    rows = _rows(lens, 140, 8, unusual=True)
    observations = frozen.score(rows)
    assert all(item.value["is_anomaly"] for item in observations)
    for item in observations:
        contributions = item.value["feature_contributions"]
        assert math.isclose(sum(contributions.values()), item.value["score"], rel_tol=1e-12)
        for name in lens.FEATURES:
            assert contributions[name] == pytest.approx(abs(item.value["feature_residuals"][name]) / len(lens.FEATURES))
        assert item.quality["review_group"] == item.value["cluster"]
    report = build_lens_review_report(frozen, observations)
    assert report["flag_drivers"]["attributed_flag_count"] == len(rows)
    assert report["flag_drivers"]["unattributed_flag_count"] == 0
    assert {item["principal_driver"] for item in report["flagged_examples_by_driver"]} == {
        "duration_hours", "rework_count"}
    assert sum(item["alert_count"] for item in report["replay"]["groups"]) == len(rows)
    assert len(report["flagged_examples_by_driver"]) == 2
    json.dumps(report)
    html = render_lens_review_html(report)
    assert "Flags by review group" in html
    assert "What drove the flags" in html
    assert "One example per principal driver" in html
    assert "<details><summary>Reference details" in html
    assert "<th>Assigned peer centre</th>" in html


def test_non_additive_explanation_is_not_aggregated_into_flag_drivers(tmp_path):
    lens = _load_example("lens", "bpi2017")
    candidate = lens.CANDIDATES[0]
    package = build_lens_package(fit_rows=_rows(lens, 0, 60),
        selection_rows=_rows(lens, 60, 30), calibration_rows=_rows(lens, 90, 30),
        candidates=(candidate,), goal="Review completed case process profiles",
        feature_metadata=lens.FEATURE_METADATA, calibration_rate=.1)
    observation = package.score(_rows(lens, 120, 1, unusual=True))[0]
    report = build_lens_review_report(package, [observation.model_copy(
        update={"value": {**dict(observation.value), "feature_contributions": {"duration_hours": 1.0}}})])
    assert report["flag_drivers"]["attributed_flag_count"] == 0
    assert report["flag_drivers"]["unattributed_flag_count"] == 1
    assert not report["flagged_examples_by_driver"]


def test_bpi_zero_spread_is_not_silently_replaced():
    lens = _load_example("lens", "bpi2017")
    with pytest.raises(ValueError, match="offer_count has zero robust spread"):
        lens.ProcessProfileCandidate(clusters=0).fit(_rows(lens, 0, 60))
