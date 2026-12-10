"""Synthetic contract tests for the standalone skill's verifier examples."""
import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "investigation"
REQUIRED_OPENING = (
    "objective", "population", "units", "success_decision", "questions",
    "outcome_metric_definitions", "evidence_scope",
)


def verify(report):
    """Small deterministic proxy for mandatory verifier gates, not truth review."""
    defects = []
    opening = report.get("business_opening", {})
    missing = [key for key in REQUIRED_OPENING if not opening.get(key)]
    if missing:
        defects.append("business opening unclear: " + ", ".join(missing))
    for index, chart in enumerate(report.get("charts", []), 1):
        absent = [key for key in ("question", "axes_units", "denominator", "finding", "implication")
                  if not chart.get(key)]
        if absent:
            defects.append(f"chart {index} lacks: " + ", ".join(absent))
    for index, model in enumerate(report.get("models", []), 1):
        if not model.get("business_purpose") or not model.get("method_rationale"):
            defects.append(f"model {index} lacks business purpose or method rationale")
    if report.get("causal_claim") and not report.get("causal_design"):
        defects.append("causal claim has no identifying design")
    if report.get("rate_claim") and not report.get("denominator"):
        defects.append("rate claim has no denominator")
    if report.get("threshold_selected_on_holdout"):
        defects.append("threshold selected on independent holdout")
    for method in report.get("omitted_methods", []):
        if method.get("applicable") and not method.get("reason"):
            defects.append("applicable method omitted without reason")
    if defects:
        return ("fail", defects)
    if report.get("scope") == "descriptive_only" and report.get("decision_limit"):
        return ("amber", [])
    return ("pass", [])


@pytest.mark.parametrize("name,expected", [
    ("superficial.json", "fail"),
    ("causal_without_design.json", "fail"),
    ("missing_denominator.json", "fail"),
    ("holdout_threshold.json", "fail"),
    ("optional_method_justified.json", "pass"),
    ("verified_aggregate.json", "pass"),
    ("descriptive_insufficient.json", "amber"),
])
def test_synthetic_verifier_fixtures(name, expected):
    report = json.loads((FIXTURES / name).read_text())
    status, _defects = verify(report)
    assert status == expected


def test_superficial_report_fails_for_missing_business_story_and_chart_context():
    report = json.loads((FIXTURES / "superficial.json").read_text())
    status, defects = verify(report)
    assert status == "fail"
    assert any("business opening unclear" in defect for defect in defects)
    assert any("chart 1 lacks" in defect for defect in defects)
