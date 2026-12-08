"""The feature ablation measures one common selection proxy, not mixed dimensions."""
import copy
import math

import numpy as np
import pytest
from threadpoolctl import threadpool_limits

from reflex.builder_datasets import _load_example
from reflex.core import build_lens_package
from reflex.review import build_lens_review_report
from datetime import UTC, datetime, timedelta
from reflex.core.models.features import EventWindowFeatures


def _rows(lens, start, count, *, unusual=False):
    result = []
    for i in range(start, start+count):
        peer, variant = i % 2, i % 7
        at = datetime(2020,1,1,tzinfo=UTC) + timedelta(days=i)
        events = float(30+25*peer+variant)
        distinct = float(12+4*peer+variant%2)
        duration = float(100+300*peer+variant*8 + (2000 if unusual and i%4==0 else 0))
        offers = float(1+peer+variant%2 + (5 if unusual and i%7==0 else 0))
        vals = (events, duration, distinct, float(4+6*peer+variant%3), offers, events-distinct)
        result.append(EventWindowFeatures(subject=f"case-{i}", window_start=at,
            window_end=at+timedelta(hours=1), feature_values=dict(zip(lens.FEATURES, vals, strict=True)),
            supporting_event_ids=(f"e-{i}",), event_count=1, cohort="completed-application"))
    return result


def _example():
    lens = _load_example("lens", "bpi2017")
    ablation = _load_example("feature_ablation", "bpi2017")
    fit, selection, cal, hold = (_rows(lens, 0, 80), _rows(lens, 80, 20),
                                 _rows(lens, 100, 40), _rows(lens, 140, 28, unusual=True))
    with threadpool_limits(limits=1):
        package = build_lens_package(fit_rows=fit, selection_rows=selection, calibration_rows=cal,
            candidates=lens.CANDIDATES, goal="Review completed process histories", calibration_rate=.1,
            source_fingerprint="test-source", feature_metadata=lens.FEATURE_METADATA)
    return lens, ablation, package, fit, selection, cal, hold


def test_common_five_coord_metric_and_separate_serving_score():
    lens, ablation, package, fit, selection, cal, hold = _example()
    before = copy.deepcopy(package.manifest)
    with threadpool_limits(limits=1):
        result = ablation.compare_ablation(package, fit, selection, cal, hold,
            ontology_profile={"trace_field_counts": {"ApplicationType": 168, "LoanGoal": 168}})
    rows = {row['key']: row for row in result['rows']}
    assert result['dependency']['maximum_absolute_residual'] == 0
    assert result['dependency']['cases_checked'] == 168
    assert result['dependency']['original_count_family_feature_share'] == 3/6
    assert result['dependency']['reduced_count_family_feature_share'] == 2/5
    assert package.manifest == before and result['approved_package_sha256'] == before['package_sha256']
    approved = [row.subject for row, obs in zip(hold, package.score(hold), strict=True) if obs.value['is_anomaly']]
    assert rows['kmeans6']['heldback_review_case_ids'] == approved
    assert rows['kmeans6']['calibration_reviews'] == package.manifest['calibration_alert_count']
    assert rows['kmeans6']['threshold'] == package.threshold
    assert len(rows['kmeans6']['scoring_features']) == 6
    assert len(rows['kmeans5']['scoring_features']) == 5
    assert 'event_count' not in rows['kmeans5']['assignment_features']
    assert 'duration_hours' not in rows['duration_blind']['assignment_features']
    assert 'duration_hours' in rows['duration_blind']['scoring_features']
    assert result['context_availability']['status'] == 'not used for context assignment'
    with threadpool_limits(limits=1):
        for approach in ablation.APPROACHES:
            row = rows[approach.key]
            reference = ablation._fit(approach, fit)
            residual, _, _ = reference.residuals(ablation._raw_matrix(selection))
            assert row['selection_proxy'] == pytest.approx(np.median(np.mean(residual[:, ablation.FIVE], axis=1)))
            assert row['selection_metric'] == ablation.COMMON_METRIC
            assert row['calibration_reviews'] <= math.ceil(.1 * len(cal))
            assert row['heldback_reviews'] == row['overlap_with_approved'] + row['new_reviews']
            assert len(approved) == row['overlap_with_approved'] + row['omitted_approved_reviews']
    assert result['assignment_only_diagnostic']['long_cases_switching_group'] <= result['long_duration_cohort']['heldback_cases']


def test_duration_blind_group_cannot_change_when_only_duration_changes():
    _, ablation, _, fit, _, _, hold = _example()
    approach = next(a for a in ablation.APPROACHES if a.key == 'duration_blind')
    with threadpool_limits(limits=1):
        model = ablation._fit(approach, fit)
    raw = ablation._raw_matrix(hold)
    changes = raw.copy(); changes[:, ablation.DURATION] *= 100
    scores, groups, references, _ = ablation._score(model, raw)
    new_scores, new_groups, new_references, _ = ablation._score(model, changes)
    np.testing.assert_array_equal(groups, new_groups)
    np.testing.assert_array_equal(references, new_references)
    assert np.all(new_scores > scores)
    np.testing.assert_allclose(references[:, ablation.TOTAL], references[:, ablation.DISTINCT]+references[:, ablation.REPEATED])


def test_dependency_failure_and_holdback_not_used_for_cutoff():
    lens, ablation, package, fit, selection, cal, hold = _example()
    altered = _rows(lens, 140, 28, unusual=False)
    with threadpool_limits(limits=1):
        initial = ablation.compare_ablation(package, fit, selection, cal, hold)
        later = ablation.compare_ablation(package, fit, selection, cal, altered)
    for a, b in zip(initial['rows'], later['rows'], strict=True):
        assert (a['selection_proxy'], a['threshold'], a['calibration_reviews']) == (b['selection_proxy'], b['threshold'], b['calibration_reviews'])
    bad = altered[0]
    bad = bad.model_copy(update={'feature_values': {**bad.feature_values, 'event_count': bad.feature_values['event_count']+1}})
    with pytest.raises(ValueError, match='source did not satisfy'):
        ablation.compare_ablation(package, fit, selection, cal, [bad, *altered[1:]])


def test_new_lay_opening_is_short_and_honest():
    lens, ablation, package, fit, selection, cal, hold = _example()
    from reflex.review_html import render_lens_review_html
    context = _load_example('review_context', 'bpi2017')
    report = build_lens_review_report(package, package.score(hold))
    rendered_context = context.context_for_report(report)
    summary = rendered_context.quick_summary
    text = ' '.join((summary.purpose, summary.finding, summary.normal, summary.action, summary.limit, summary.example))
    assert len(text.split()) <= 100
    assert 'including duration' in text and 'not pre-defined' in text
    assert f"{report['replay']['alert_count']} of {len(hold)}" in text
    assert 'not proof' in text
    with threadpool_limits(limits=1):
        report['feature_ablation'] = ablation.compare_ablation(package, fit, selection, cal, hold)
    html = render_lens_review_html(report, context=rendered_context)
    assert 'What if we remove overlapping measurements?' in html
    assert 'K-means, duration excluded from grouping' in html
