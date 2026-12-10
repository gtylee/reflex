"""Synthetic contract tests for the standalone skill's verifier examples."""
import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "investigation"
REQUIRED_OPENING = (
    "objective", "population", "units", "success_decision", "questions",
    "outcome_metric_definitions", "evidence_scope", "domain_process_story",
    "representative_vignette", "event_terms_defined",
)


def verify(report):
    """Small deterministic proxy for mandatory verifier gates, not truth review."""
    defects = []
    opening = report.get("business_opening", {})
    missing = [key for key in REQUIRED_OPENING if not opening.get(key)]
    if missing:
        defects.append("business opening unclear: " + ", ".join(missing))
    common = ("business_story_first", "question", "importance", "population", "time_window", "units",
              "outcome_decision", "metric_meaning", "why_metric", "support_or_disconfirm",
              "answer", "interpretation", "concrete_example", "working_theory", "theory_status",
              "supporting_evidence", "contradicting_evidence", "competing_explanations",
              "what_changes_mind", "follow_up_questions_data", "next_steps")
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
            else:
                text = " ".join(str(item[key]) for key in common).lower()
                if any(phrase in text for phrase in ("more analysis is needed", "results are interesting",
                                                      "the data speaks for itself", "tbd", "n/a")):
                    defects.append(f"{kind[:-1]} {index} uses empty boilerplate")
                theory = str(item["working_theory"]).lower()
                if len(theory.split()) < 7 or not any(marker in theory for marker in
                        ("may", "might", "could", "hypothesis", "unresolved", "cannot infer", "not enough evidence")):
                    defects.append(f"{kind[:-1]} {index} gives a sterile summary instead of a qualified explanation")
                if not isinstance(item.get("competing_explanations"), list) or len(item["competing_explanations"]) < 2:
                    defects.append(f"{kind[:-1]} {index} does not rank at least two competing explanations")
                elif any(not isinstance(entry, dict) or not entry.get("rank") or not entry.get("explanation")
                         or not entry.get("evidence") for entry in item["competing_explanations"]):
                    defects.append(f"{kind[:-1]} {index} does not rank explanations with evidence")
                if item.get("theory_status") == "causal_fact" and not item.get("causal_design"):
                    defects.append(f"{kind[:-1]} {index} presents unsupported causal narrative")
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


def test_blind_reader_needs_domain_story_and_representative_case():
    report = json.loads((FIXTURES / "optional_method_justified.json").read_text())
    del report["business_opening"]["representative_vignette"]
    status, defects = verify(report)
    assert status == "fail"
    assert any("business opening unclear: representative_vignette" in defect for defect in defects)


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


@pytest.mark.parametrize("name,expected_defect", [
    ("sterile_summary.json", "sterile summary"),
    ("empty_boilerplate.json", "empty boilerplate"),
    ("unsupported_causal_story.json", "unsupported causal narrative"),
])
def test_explanatory_narrative_must_be_human_and_evidence_calibrated(name, expected_defect):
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
