"""BPI example uses the same reusable attribution and reporting contracts."""

from datetime import UTC, datetime, timedelta
import json
import math
from html.parser import HTMLParser

import pytest

from reflex.builder_datasets import _load_example
from reflex.core import build_lens_package, load_lens_package
from reflex.core.models.features import EventWindowFeatures
from reflex.review import build_lens_review_report
from reflex.review_html import FeaturePresentation, render_lens_review_html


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
    context = _load_example("review_context", "bpi2017").BPI_REVIEW_CONTEXT
    html = render_lens_review_html(report, context=context)
    assert "Which loan applications need a closer look?" in html
    assert "8 of 8" in html
    assert "Why they were marked" in html
    assert "Examples to investigate" in html
    assert "What to check:" in html
    assert "Typical reference" in html
    assert "Case ID, exact values, technical score and source evidence" in html
    assert "Assigned peer centre" in html  # supplied only in collapsed technical evidence
    assert "days" in html

    # Build the report from a mixed held-back slice; the comparable normal
    # example comes from the same model-assigned group as a flagged exemplar.
    mixed = observations + frozen.score(_rows(lens, 160, 8))
    mixed_report = build_lens_review_report(frozen, mixed)
    flagged_groups = {item["group"] for item in mixed_report["flagged_examples_by_driver"]}
    assert mixed_report["comparable_unflagged_examples"]
    assert all(item["group"] in flagged_groups
               for item in mixed_report["comparable_unflagged_examples"])
    mixed_html = render_lens_review_html(mixed_report, context=context)
    assert "was compared with the same historical group" in mixed_html
    assert "not proof that everything was fine" in mixed_html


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


class _DefaultVisibleText(HTMLParser):
    """Collect user-facing text without closed audit disclosures."""
    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"details", "style", "head"}:
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in {"details", "style", "head"}:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)

    @property
    def text(self):
        return " ".join(self.parts)


def test_phone_default_view_answers_review_questions_without_exposing_audit_values():
    lens = _load_example("lens", "bpi2017")
    context = _load_example("review_context", "bpi2017").BPI_REVIEW_CONTEXT
    candidate = lens.CANDIDATES[1]
    package = build_lens_package(
        fit_rows=_rows(lens, 0, 60), selection_rows=_rows(lens, 60, 20),
        calibration_rows=_rows(lens, 80, 60), candidates=(candidate,),
        goal="Review completed case process profiles", feature_metadata=lens.FEATURE_METADATA,
        calibration_rate=.1)
    observations = package.score(_rows(lens, 140, 4, unusual=True) + _rows(lens, 144, 4))
    report = build_lens_review_report(package, observations)
    rendered = render_lens_review_html(report, context=context)
    parser = _DefaultVisibleText()
    parser.feed(rendered)
    visible = parser.text
    assert "loan application" in visible
    assert "4 of 8" in visible
    assert "What to do:" in visible
    assert "Typical values are comparisons, not limits" in visible
    assert "Unusual processing time" in visible
    assert "days" in visible
    assert "review cutoff" in visible  # plain-language distinction for unflagged cases
    assert "not a judgment" in visible
    assert "package_sha256" not in visible
    assert "reference_details" not in visible
    assert "supporting_event_ids" not in visible
    assert package.manifest["package_sha256"] in rendered
    assert "source_recipe" in rendered
    with pytest.raises(ValueError, match="positive and finite"):
        FeaturePresentation("Invalid", "Check", units_per_display_unit=0)


def test_technical_walkthrough_visible_and_reconciles_saved_score():
    lens = _load_example("lens", "bpi2017")
    context = _load_example("review_context", "bpi2017").BPI_REVIEW_CONTEXT
    package = build_lens_package(
        fit_rows=_rows(lens, 0, 60), selection_rows=_rows(lens, 60, 20),
        calibration_rows=_rows(lens, 80, 60), candidates=lens.CANDIDATES,
        goal="Review completed case process profiles", feature_metadata=lens.FEATURE_METADATA,
        calibration_rate=.1)
    observations = package.score(_rows(lens, 140, 4, unusual=True) + _rows(lens, 144, 4))
    report = build_lens_review_report(package, observations)
    html = render_lens_review_html(report, context=context)
    parser = _DefaultVisibleText()
    parser.feed(html)
    visible = parser.text
    for item in (
        "How REFLEX actually works", "What goes into the lens", "Source calculation:",
        "Learn, select, calibrate, then replay", "Why this candidate won",
        "One pooled reference", "Clustered peer references", "K-means", "MAD",
        "Used scale", "Worked example:", "Sum of all contributions", "Recorded cutoff:",
        "Held-back replay:", "No reviewer verdicts have been recorded",
    ):
        assert item in visible
    assert "not a probability" in visible
    assert "no measured precision, recall" in visible
    assert report["calibration"]["threshold"] == package.threshold
    assert report["calibration"]["comparator"] == ">"
    assert report["flagged_examples_by_driver"][0]["supporting_event_ids"][0] not in visible
    # Old archive reports contain threshold in the exact observations only.
    legacy = {**report, "calibration": {key: value for key, value in report["calibration"].items()
                                       if key not in {"threshold", "comparator"}}}
    rendered = render_lens_review_html(legacy, context=context)
    assert f"Recorded cutoff: <strong>{package.threshold:,.5f}".rstrip("0").rstrip(".") in rendered
    exemplar = report["flagged_examples_by_driver"][0]
    invalid = {**exemplar, "reference_details": {}}
    broken = {**report, "flagged_examples_by_driver": [invalid]}
    assert "lacks the feature reference or scale needed" in render_lens_review_html(broken, context=context)
