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
SUMMARY_FIELDS = (
    "business_objective", "normal_process", "overall_picture", "dominant_findings",
    "business_consequences", "best_supported_explanation", "unknowns", "actions", "narrative",
)
TEACHBACK_FIELDS = (
    "business_objective", "normal_process", "overall_picture", "business_consequences",
    "working_explanation", "unknowns", "prioritized_actions",
)
ONTOLOGY_FIELDS = (
    "entities_roles", "normal_interaction_example", "lifecycle_event_grain",
    "event_timing", "known_semantics", "inferred_hypotheses", "desired_outcome",
    "inferred_user_problem", "answerability", "ontology_evidence_refs",
    "plain_language_story", "unfamiliar_terms", "defined_terms", "beginner_teachback",
)
ONTOLOGY_TEACHBACK_FIELDS = (
    "who_what", "normal_interaction", "event_grain_timing", "outcome",
    "intended_problem", "answerability", "known_vs_inferred",
)
HEADLINE_METRIC_FIELDS = (
    "label", "metric_kind", "human_unit", "denominator", "normal_comparator",
    "affected_cases_frequency", "typical_magnitude", "materiality", "persistence",
    "business_interpretation", "permitted_use", "evidence_ref", "normal_process_first",
)


def verify(report):
    """Small deterministic proxy for mandatory verifier gates, not truth review."""
    defects = []
    opening = report.get("business_opening", {})
    missing = [key for key in REQUIRED_OPENING if not opening.get(key)]
    if missing:
        defects.append("business opening unclear: " + ", ".join(missing))
    framing = report.get("ontology_framing", {})
    missing_framing = [key for key in ONTOLOGY_FIELDS if not framing.get(key)]
    if missing_framing:
        defects.append("ontology business framing unclear: " + ", ".join(missing_framing))
    evidence_refs = set(framing.get("ontology_evidence_refs", []))
    for semantic in framing.get("known_semantics", []):
        if not semantic.get("evidence_ref") or semantic["evidence_ref"] not in evidence_refs:
            defects.append("confirmed ontology meaning lacks cited evidence")
    for hypothesis in framing.get("inferred_hypotheses", []):
        if hypothesis.get("status") != "hypothesis":
            defects.append("inferred ontology meaning is not labeled as a hypothesis")
    undefined = [term for term in framing.get("unfamiliar_terms", [])
                 if term not in framing.get("defined_terms", {})]
    if undefined:
        defects.append("ontology framing has unexplained jargon: " + ", ".join(undefined))
    teachback = framing.get("beginner_teachback", {})
    if not isinstance(teachback, dict) or any(not teachback.get(key) for key in ONTOLOGY_TEACHBACK_FIELDS):
        defects.append("ontology framing fails beginner teach-back")
    if framing.get("schema_dump"):
        defects.append("ontology framing is a schema dump, not a plain-language story")
    summary = report.get("first_page_summary", {})
    missing_summary = [key for key in SUMMARY_FIELDS if not summary.get(key)]
    if missing_summary:
        defects.append("first-page summary unclear: " + ", ".join(missing_summary))
    else:
        if not isinstance(summary["actions"], list) or len(summary["actions"]) not in (2, 3):
            defects.append("first-page summary must prioritize two or three actions")
        if len(summary["narrative"].split()) < 60:
            defects.append("first-page summary is not a connected, self-contained narrative")
        if summary.get("format") in ("metrics_table", "table_of_contents", "disconnected_facts"):
            defects.append("first-page summary is only a metrics table, contents list, or disconnected facts")
    teachback = report.get("first_page_teachback", {})
    missing_teachback = [key for key in TEACHBACK_FIELDS if not teachback.get(key)]
    if missing_teachback:
        defects.append("first-page blind teach-back incomplete: " + ", ".join(missing_teachback))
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
    metrics = report.get("headline_metrics", [])
    if not metrics:
        defects.append("report has no headline metric with business meaning")
    for index, metric in enumerate(metrics, 1):
        missing_metric = [key for key in HEADLINE_METRIC_FIELDS if not metric.get(key)]
        if missing_metric:
            defects.append(f"headline metric {index} lacks business meaning: " + ", ".join(missing_metric))
        if metric.get("metric_kind") in {"excess_days", "anomaly_score"}:
            permitted = str(metric.get("permitted_use", "")).lower()
            if metric.get("claims_as_actual_delay_or_loss") or not any(
                    term in permitted for term in ("prioritization", "prioritisation", "appendix")):
                defects.append(f"headline metric {index} presents a prioritization score as actual delay or loss")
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
    ("first_page_metrics_only.json", "only a metrics table"),
    ("first_page_toc.json", "only a metrics table"),
])
def test_first_page_must_stand_alone_as_a_human_summary(name, expected_defect):
    report = json.loads((FIXTURES / name).read_text())
    status, defects = verify(report)
    assert status == "fail"
    assert any(expected_defect in defect for defect in defects)


@pytest.mark.parametrize("name,expected_defect", [
    ("unsupported_ontology_story.json", "confirmed ontology meaning lacks cited evidence"),
    ("ontology_jargon_dump.json", "schema dump"),
])
def test_beginner_framing_must_match_ontology_evidence(name, expected_defect):
    report = json.loads((FIXTURES / name).read_text())
    status, defects = verify(report)
    assert status == "fail"
    assert any(expected_defect in defect for defect in defects)


@pytest.mark.parametrize("name,expected_defect", [
    ("meaningless_metric_headline.json", "presents a prioritization score as actual delay or loss"),
    ("metric_without_denominator_or_comparator.json", "lacks business meaning"),
])
def test_headline_metrics_must_be_interpretable_and_not_overclaim(name, expected_defect):
    report = json.loads((FIXTURES / name).read_text())
    status, defects = verify(report)
    assert status == "fail"
    assert any(expected_defect in defect for defect in defects)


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
