from datetime import datetime, timedelta, timezone

import pytest

from reflex.builder_profiles import RobustDeviationCandidate
from reflex.core.lens_builder import build_lens_package
from reflex.core.models.features import EventWindowFeatures
from reflex.core.storage import StateStore
from reflex.review import ReviewVerdict, VerdictLedger, build_lens_review_report


def rows(values, *, cohort="all", offset=0):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [EventWindowFeatures(
        subject=f"s-{offset + index}", window_start=start + timedelta(minutes=offset + index),
        window_end=start + timedelta(minutes=offset + index + 1),
        feature_values={"review_signal": float(value)}, supporting_event_ids=(f"e-{offset + index}",),
        event_count=1, cohort=cohort)
        for index, value in enumerate(values)]


def metadata():
    return [{"name": "review_signal", "label": "Amount", "unit": "USD", "description": "Amount under review.",
             "source_recipe": "source.amount -> signal"}]


def test_package_records_group_rates_and_warns_without_forcing_parity():
    fit = rows([float(i % 4) for i in range(40)], offset=0)
    selection = rows([float(i % 4) for i in range(20)], offset=40)
    calibration = rows([float(i % 4) for i in range(80)], cohort="ordinary", offset=60)
    calibration += rows([10.0 + i for i in range(20)], cohort="high-value", offset=140)
    package = build_lens_package(
        fit_rows=fit, selection_rows=selection, calibration_rows=calibration,
        candidates=(RobustDeviationCandidate(center="median"),), goal="Review high amounts",
        calibration_rate=.1, feature_metadata=metadata())

    groups = {item["group"]: item for item in package.manifest["calibration_group_diagnostics"]}
    assert groups["high-value"]["row_count"] == 20
    assert groups["high-value"]["warning"] is True
    assert groups["high-value"]["observed_rate"] > .2
    assert groups["ordinary"]["warning"] is False
    assert package.manifest["feature_metadata"] == metadata()
    assert package.manifest["comparator"] == ">"  # no per-group threshold adjustment
    high = package.score([calibration[-1]])[0]
    assert list(high.value["feature_metadata"]) == metadata()
    assert high.value["feature_contributions"]["review_signal"] == high.value["score"]


def test_feature_metadata_is_required_to_match_ordered_candidate_schema():
    with pytest.raises(ValueError, match="names and order"):
        build_lens_package(
            fit_rows=rows([1, 2, 3], offset=0), selection_rows=rows([2, 3], offset=3),
            calibration_rows=rows([1, 2], offset=5),
            candidates=(RobustDeviationCandidate(center="median"),), goal="Review values",
            feature_metadata=[{**metadata()[0], "name": "wrong"}])


def test_zero_spread_requires_visible_policy_and_records_the_decision():
    training = rows([5, 5, 5], offset=0)
    with pytest.raises(ValueError, match="zero training spread"):
        RobustDeviationCandidate(center="median").fit(training)

    explicit = RobustDeviationCandidate(center="median", zero_spread_policy="unit_scale")
    model = explicit.fit(training)
    assert model["zero_spread_decision"] == "explicit_unit_scale"
    assert explicit.fit_diagnostics(model)["scale_used"] == 1.0

    domain_scaled = RobustDeviationCandidate(center="median", zero_spread_policy="fixed_domain_scale",
                                             fixed_domain_scale=2.5)
    assert domain_scaled.fit(training)["scale"] == 2.5

    dropped = RobustDeviationCandidate(center="median", zero_spread_policy="drop")
    dropped_model = dropped.fit(training)
    assert dropped_model["zero_spread_decision"] == "dropped_zero_spread_feature"
    assert dropped.score(dropped_model, rows([5, 100], offset=3)) == [0.0, 0.0]


def test_standard_report_and_verdict_are_bound_to_observation_version(tmp_path):
    package = build_lens_package(
        fit_rows=rows([float(i % 4) for i in range(40)], offset=0),
        selection_rows=rows([float(i % 4) for i in range(20)], offset=40),
        calibration_rows=rows([float(i % 4) for i in range(20)], offset=60),
        candidates=(RobustDeviationCandidate(center="median"),), goal="Review high amounts",
        calibration_rate=.1, feature_metadata=metadata())
    observations = package.score(rows([1.0, 50.0], cohort="new", offset=80))
    report = build_lens_review_report(package, observations)
    assert report["lens"]["package_sha256"] == package.manifest["package_sha256"]
    assert report["data_splits"]["fit"]["fit_row_count"] == 40
    assert report["candidate_selection"]["selected_candidate"] == package.manifest["candidate_ref"]
    assert report["replay"]["groups"][0]["row_count"] == 2
    assert report["flagged_examples"][0]["supporting_event_ids"] == ["e-81"]
    with pytest.raises(ValueError, match="exact lens package"):
        build_lens_review_report(package, [observations[0].model_copy(update={"lens_version": "other"})])

    state = StateStore(tmp_path / "state.sqlite")
    try:
        ledger = VerdictLedger(state)
        verdict = ledger.record(observations[1], verdict=ReviewVerdict.USEFUL,
                                reviewer_id="reviewer-1", rationale="Clear high-value exception")
        saved = ledger.for_observation(observations[1].observation_id)
        assert saved == [verdict]
        assert saved[0].lens_version == package.version
        assert saved[0].verdict == ReviewVerdict.USEFUL
        assert saved[0].package_sha256 == package.manifest["package_sha256"]
        report = build_lens_review_report(package, observations, verdicts=saved)
        assert report["reviewer_verdicts"][0]["observation_id"] == observations[1].observation_id
        with pytest.raises(ValueError, match="exact lens package"):
            build_lens_review_report(package, observations,
                                     verdicts=[saved[0].model_copy(update={"package_sha256": "other"})])
        with pytest.raises(ValueError, match="package digest"):
            ledger.record(observations[1].model_copy(update={"provenance": {}}),
                          verdict=ReviewVerdict.USEFUL, reviewer_id="reviewer-2",
                          rationale="Missing source package identity")
    finally:
        state.close()
