"""Lay review contracts distinguish fitted history, fixed rules, and missing evidence."""

from dataclasses import replace
from html.parser import HTMLParser

import pytest

from reflex.review_html import ReviewDisplayContext, FeaturePresentation, render_lens_review_html
from reflex.review_technical import TechnicalReviewContext
from reflex.review_workflow import render_workflow


def context(**changes):
    return replace(ReviewDisplayContext(
        title="Which completed periods need a closer look?", purpose="Investigate the measured result.",
        item_singular="period", item_plural="periods", normal_explanation="Use the recorded comparison.",
        reviewer_action="Check the underlying records.", caveat="Not proof of an error.",
        group_explanation="Use the recorded groups.", group_investigation="Check group support.",
        features={"share": FeaturePresentation("Unusual share", "Inspect the source mix.",
                                                label="Share of records", display_unit="%",
                                                units_per_display_unit=.01, decimals=1)}), **changes)


def report():
    first = {"subject": "one", "group": "all", "score": .8, "threshold": .5,
             "feature_values": {"share": .8}, "reference_values": None,
             "reason": "Recorded majority rule", "supporting_event_ids": ["raw-flag"]}
    other = {"subject": "two", "group": "all", "score": .4, "threshold": .5,
             "feature_values": {"share": .4}, "reference_values": None,
             "supporting_event_ids": ["raw-unflagged"]}
    return {"report_format": "reflex.rule-review.v1", "lens": {"goal": "Check share", "fitted_package": False},
            "feature_metadata": [{"name": "share", "label": "Share of records", "unit": "fraction",
                                  "description": "Measured share", "source_recipe": "count / total"}],
            "replay": {"observation_count": 2, "alert_count": 1, "observed_alert_rate": .5,
                       "groups": [{"group": "all", "row_count": 2, "alert_count": 1,
                                   "observed_alert_rate": .5}]},
            "calibration": {"groups": []}, "data_splits": {"fit": None, "selection": None, "calibration": None},
            "candidate_selection": {"candidates": []}, "fit_diagnostics": {},
            "flag_drivers": {"features": [{"feature": "share", "principal_flag_count": 1}],
                             "unattributed_flag_count": 0},
            "flagged_examples_by_driver": [{**first, "principal_driver": "share"}],
            "flagged_examples": [first], "unflagged_examples": [other],
            "same_capture_comparison": other, "limitations": ["No history."]}


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"details", "style", "head", "script"}:
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in {"details", "style", "head", "script"}:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def visible(html):
    parser = VisibleText()
    parser.feed(html)
    return " ".join(parser.parts)


def test_fixed_rule_same_capture_keeps_actual_comparison_without_inventing_history():
    tech = TechnicalReviewContext(
        source_explanation="One capture.", split_explanation="No training.",
        candidate_labels={}, candidate_comparison="The fixed rule was supplied.",
        grouping_explanation="No fitted groups.", scaling_explanation="No scaling.",
        score_explanation="Compare the measured share.", cutoff_explanation="Fixed 50% rule.",
        limitations="No historical accuracy estimate.", feedback_explanation="Review evidence.")
    rendered = render_lens_review_html(report(), context=context(
        review_intent="rule_review", reference_kind="same_capture",
        material_finding="One of two periods crossed the recorded rule.", technical=tech))
    text = visible(rendered)
    assert "Rule-based review" in text and "one of two" in text.lower()
    assert "80 %" in text and "40 %" in text
    assert "from the recorded sample, not an estimate of historically typical behaviour" in text
    assert "No fitted historical reference" in text and "Typical reference" not in text
    assert "No historical fitting" in text and "winning candidate is refitted" not in text
    assert "No empirical calibration" in text
    assert "raw-flag" not in text and "raw-flag" in rendered


def test_unattributed_flag_still_displays_measured_values_and_no_fabricated_cause():
    data = report()
    data["flagged_examples_by_driver"] = []
    data["flag_drivers"] = {"features": [], "unattributed_flag_count": 1}
    html = render_lens_review_html(data, context=context(reference_kind="none"))
    text = visible(html)
    assert "Recorded review finding 1" in text and "80 %" in text
    assert "does not identify individual score drivers" in text
    assert "Recorded majority rule" in text
    assert "Typical reference" not in text
    assert "raw-flag" not in text


def test_review_context_cannot_present_unissued_forecast_as_review_counts():
    with pytest.raises(ValueError, match="completed review"):
        context(review_intent="forecast")
    text = visible(render_lens_review_html(report(), context=context(review_intent="forecast_error_review")))
    assert "Review of completed prediction errors" in text


def test_optional_candidate_temporal_and_incident_evidence_is_explicit_and_visible():
    data = report()
    data["candidate_diagnostics"] = {"summary": "Staged checks only; retain current rule.",
        "rows": [{"label": "New candidate", "selection_proxy": "not comparable", "heldback_reviews": 1,
                  "overlap_with_approved": 1, "note": "No additional finding."}]}
    data["temporal_contract"] = {"summary": "Timestamp meaning is source-clock only.",
        "fields": [{"label": "Available-at time", "value": "Unknown"}], "limitations": "Retrospective."}
    data["incident_summary"] = {"summary": "Consecutive excursions grouped.", "metrics": [
        {"label": "Review episodes", "value": 1}], "limitations": "No truth labels."}
    text = visible(render_lens_review_html(data, context=context()))
    for phrase in ("Other approaches we compared", "Staged checks only", "Same reviews as approved model",
                   "When was the information available?", "Available-at time",
                   "From repeated flags to review workload", "Review episodes"):
        assert phrase in text
    assert "Fit time (seconds)" not in text


def test_bau_window_grain_does_not_tell_people_there_are_open_cases():
    html = render_workflow({"bau": {"description": "Recorded arrival replay", "observation_grain": "window",
        "completed_label": "Scored market hours", "batches": [{"label": "Batch 1", "source_records": 3,
            "completed_cases": 3, "open_cases": 0, "reviews": 1, "cursor": 3, "decision_cursor": 3,
            "note": "Scored completed windows.", "new_reviews": []}], "batch_match": True,
        "runtime_model_calls": 0, "external_actions": False, "limitations": "Not a live connection."}})
    assert "Scored market hours" in html and "Open cases" not in html
    assert "not a live service" in html and "Runtime LLM calls: 0" in html
