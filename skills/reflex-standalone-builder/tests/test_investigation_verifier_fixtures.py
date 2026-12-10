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
    common = ("business_story_first", "question", "importance", "population", "time_window", "units",
              "outcome_decision", "metric_meaning", "why_metric", "support_or_disconfirm")
    for kind in ("sections", "lenses", "charts", "models", "recommendations"):
        for index, item in enumerate(report.get(kind, []), 1):
            absent = [key for key in common if not item.get(key)]
            if kind == "charts":
                absent.extend(key for key in ("axes_units", "denominator", "finding", "implication")
                              if not item.get(key))
            if kind in ("lenses", "models") and not item.get("method_rationale"):
                absent.append("method_rationale")
            if kind == "recommendations":
                absent.extend(key for key in ("action", "owner", "reach") if not item.get(key))
            if absent:
                defects.append(f"{kind[:-1]} {index} lacks: " + ", ".join(absent))
    if report.get("causal_claim") and not report.get("causal_design"):
        defects.append("causal claim has no identifying design")
    if report.get("rate_claim") and not report.get("denominator"):
        defects.append("rate claim has no denominator")
    if report.get("threshold_selected_on_holdout"):
        defects.append("threshold selected on independent holdout")
    for method in report.get("omitted_methods", []):
        if method.get("applicable") and not method.get("reason"):
            defects.append("applicable method omitted without reason")
    for measure in report.get("measures", []):
        if measure.get("kind") not in {"volume", "incidence", "rate", "duration"}:
            defects.append("measure does not distinguish volume/incidence/rate/duration")
        if measure.get("kind") in {"incidence", "rate"} and not measure.get("denominator"):
            defects.append(f"{measure.get('kind')} has no denominator")
    burden = report.get("burden_allocation")
    if burden:
        values = burden.get("contributions", [])
        if not burden.get("disjoint") or not burden.get("allocation_rule"):
            defects.append("burden contributions overlap or lack an allocation rule")
        elif sum(values) != burden.get("total"):
            defects.append("disjoint burden contributions do not reconcile to total")
    if report.get("reader_check") is False:
        defects.append("naive reader cannot explain report item and decision")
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


@pytest.mark.parametrize("name,expected_defect", [
    ("chart_without_context.json", "chart 1 lacks"),
    ("overlapping_burden.json", "burden contributions overlap"),
    ("reader_cannot_restate.json", "naive reader cannot explain"),
])
def test_report_context_gates_fail_closed(name, expected_defect):
    report = json.loads((FIXTURES / name).read_text())
    status, defects = verify(report)
    assert status == "fail"
    assert any(expected_defect in defect for defect in defects)


@pytest.mark.parametrize("kind", ["sections", "lenses", "models", "recommendations"])
def test_each_report_component_starts_with_business_context(kind):
    report = json.loads((FIXTURES / "optional_method_justified.json").read_text())
    report[kind] = [{"business_story_first": False, "technical_method": "details first"}]
    status, defects = verify(report)
    assert status == "fail"
    assert any(f"{kind[:-1]} 1 lacks" in defect for defect in defects)
