"""Present a REFLEX review report in plain language, with exact audit detail."""

from __future__ import annotations

from typing import Any, Mapping

from .review_workflow import WORKFLOW_CSS, render_workflow
from .review_technical import render_technical_walkthrough, render_candidate_diagnostics
from .review_cards import _bar_rows, _audit, _exemplar, _alternate_cards, _normal_example, disclose
from .review_summary import compact_header
from .review_visuals import CHART_CSS
from .review_presentation import (
    FeaturePresentation, ReviewDisplayContext, ReviewSummary,
    _text, _count, _pct, _label, _display, _group_name, _comparison_feature,
)


def render_lens_review_html(report: Mapping[str, Any], *, context: ReviewDisplayContext | None = None) -> str:
    """Render the review decision before any technical diagnostics.

    Domain callers supply business context, reviewer questions and familiar
    units. A report lacking context or exact native-unit evidence must not
    invent either. Technical and raw source details remain inspectable.
    """
    lens = report["lens"]
    replay = report["replay"]
    driver_report = report["flag_drivers"]
    if context is None:
        historical = (report.get("report_format") == "reflex.lens-review.v1"
                      or lens.get("fitted_package") is True)
        context = ReviewDisplayContext(
            title=lens["goal"], purpose="Review unusual observations in historical data.",
            item_plural="observations", item_singular="observation",
            normal_explanation=("The fitted reference describes expected patterns from earlier data."
                                if historical else "A fitted historical reference is not recorded."),
            reviewer_action="Inspect the linked source evidence and confirm whether review is warranted.",
            caveat="A flag is not proof of a problem.",
            group_explanation="These groups compare observations using the recorded grouping rule.",
            group_investigation="Check whether the comparison is appropriate for this group.",
            review_intent="anomaly_review" if historical else "rule_review",
            reference_kind="historical" if historical else "none")
    metadata = {row["name"]: row for row in report.get("feature_metadata", [])}
    groups = replay.get("groups", [])
    order = {str(group["group"]): index for index, group in enumerate(groups, 1)}
    drivers = {row["feature"]: row["principal_flag_count"] for row in driver_report["features"]}
    nonzero = [row for row in driver_report["features"] if row["principal_flag_count"] > 0]
    driver_chart = _bar_rows([
        (_label(row["feature"], metadata, context), row["principal_flag_count"],
         f'{_count(row["principal_flag_count"])} primarily flagged')
        for row in nonzero], label="Main reasons for review")
    unassigned = driver_report["unattributed_flag_count"]
    breakdown_note = (f"{_count(unassigned)} flagged {_text(context.item_plural)} have no reliable "
                      "feature-by-feature explanation." if unassigned else
                      ("Each flag is counted once, under the largest contributor to its review score."
                       if nonzero else "No feature-specific flags were recorded."))
    group_chart = _bar_rows([
        (_group_name(str(row["group"]), order, context), row["alert_count"],
         f'{_count(row["alert_count"])} of {_count(row["row_count"])} · {_pct(row["observed_alert_rate"])}')
        for row in groups], label="Review frequency by similar-pattern group")
    warnings = [row for row in (report.get("calibration") or {}).get("groups", []) if row.get("warning")]
    warning_copy = "".join(
        f'<p><b>{_text(_group_name(str(row["group"]), order, context))} was marked much more often than planned.</b> '
        f'When the review cutoff was set using earlier data, {_count(row["alert_count"])} of '
        f'{_count(row["row_count"])} were marked ({_pct(row["observed_rate"])}; overall '
        f'target {_pct(row["requested_pooled_rate"])}). This does not establish that this group has more problems.</p>'
        for row in warnings)
    group_warning = (f'<aside class="warning">{warning_copy}<p><b>Next check:</b> '
                     f'{_text(context.group_investigation)}</p></aside>' if warnings else "")
    group_section = (f'<section><h2>Does one group get more reviews?</h2>'
                     f'<p>{_text(context.group_explanation)}</p>{group_chart}{group_warning}</section>'
                     if len(groups) > 1 or warnings else "")
    exemplars = report.get("flagged_examples_by_driver", [])
    case_cards = "".join(_exemplar(item, item["principal_driver"], drivers[item["principal_driver"]],
                                  metadata=metadata, context=context) for item in exemplars)
    if not case_cards:
        case_cards = _alternate_cards(report, metadata, context)
    normal = _normal_example(report, exemplars, metadata, context)
    normal_title = ("What an unflagged case looks like" if context.reference_kind == "historical"
                    else "Compare with an unflagged observation")
    total = replay["observation_count"]
    flagged = replay["alert_count"]
    rate = replay["observed_alert_rate"]
    reason_labels = [_label(row["feature"], metadata, context).lower() for row in nonzero[:3]]
    top_reasons = (", ".join(reason_labels[:-1]) + " and " + reason_labels[-1]
                   if len(reason_labels) > 1 else (reason_labels[0] if reason_labels else ""))
    why = ((f"The rule refers to {_text(top_reasons)}." if context.review_intent == "rule_review"
            else f"The most common reasons for review were {_text(top_reasons)}.") if top_reasons
           else ("No cases were marked in this saved review." if not flagged
                 else "The saved report does not identify individual score drivers."))
    material_finding = (f'<p class="finding">{_text(context.material_finding)}</p>'
                        if context.material_finding else "")
    if report.get("feature_metadata_complete") is False:
        material_finding += '<p class="note">Some feature meanings are not recorded; verify the source mapping.</p>'
    review_caption = {
        "anomaly_review": "Historical review",
        "forecast_error_review": "Review of completed prediction errors",
        "regime_review": "Review of sustained changes",
        "rule_review": "Rule-based review",
    }[context.review_intent]
    top_comparison = ""
    if exemplars:
        first = exemplars[0]
        name = first["principal_driver"]
        measure = _comparison_feature(name, context)
        observed = (first.get("feature_values") or {}).get(measure)
        reference = (first.get("reference_values") or {}).get(measure)
        if (measure is not None and context.reference_kind == "historical"
                and observed is not None and reference is not None):
            top_comparison = (
                f'<p class="quick-example">For example, {_text(_label(measure, metadata, context).lower())}: '
                f'<b>{_display(measure, observed, metadata, context)}</b> versus '
                f'<b>{_display(measure, reference, metadata, context)}</b> for the historical comparison.</p>')
    technical_html = (render_technical_walkthrough(report, context.technical)
                      if context.technical else render_candidate_diagnostics(report)
                      + render_candidate_diagnostics(report, key="feature_ablation",
                                                     heading="What if we remove overlapping measurements?"))
    method_link = '<p class="method-link"><a href="#method">Read how the lens works ↓</a></p>' if context.technical else ""
    compact = context.quick_summary is not None
    chart_html = [chart.render() for chart in context.charts]
    chart_html = [chart for chart in chart_html if chart]
    lead_chart = chart_html[0] if chart_html and compact else ""
    remaining_charts = "".join(chart_html[1:] if lead_chart else chart_html)
    workflow_html = render_workflow(report, compact=compact)
    if compact:
        technical_html = disclose(technical_html, "How it works and how we tested it", "method-panel")
    workflow_links = " · ".join(
        f'<a href="#{key}">{label}</a>' for key, label in
        (("ontology", "See what the data means"), ("bau", "Watch new data arrive")) if report.get(key))
    if workflow_links:
        method_link += f'<p class="method-link">{workflow_links}</p>'
    if compact:
        header_html = compact_header(report, context, review_caption, method_link, top_comparison, lead_chart)
        context_details = disclose(
            f'<section><h2>Full business context</h2><p>{_text(context.purpose)}</p>{material_finding}'
            f'<p>{_text(context.normal_explanation)} {why}</p>'
            f'<p><b>Reviewer action:</b> {_text(context.reviewer_action)}</p>'
            f'<p>{_text(context.caveat)}</p></section>',
            "Additional context and limitations", "business-context")
    else:
        header_html = (f'<header><p class="eyebrow">REFLEX · {_text(review_caption)}</p><h1>{_text(context.title)}</h1>'
                       f'<p>{_text(context.purpose)}</p><p class="hero-number">{_count(flagged)} of {_count(total)}</p>'
                       f'<p class="hero-label">{_text(context.item_plural)} worth reviewing ({_pct(rate)})</p>'
                       f'{material_finding}<p>{_text(context.normal_explanation)} {why}</p>{top_comparison}'
                       f'<p><b>What to do:</b> {_text(context.reviewer_action)}</p>'
                       f'<p class="caveat">{_text(context.caveat)}</p>{method_link}</header>')
        context_details = ""
    # A compact complete audit section, including recipes, raw split and
    # calibration counts, package identity, and zero-spread decisions.
    audit_report = {key: report.get(key) for key in
                    ("lens", "source_fingerprint", "feature_metadata", "data_splits",
                     "candidate_selection", "fit_diagnostics", "calibration", "replay",
                     "flag_drivers", "limitations", "reviewer_verdicts", "ontology", "bau",
                     "candidate_diagnostics", "feature_ablation", "temporal_contract", "incident_summary",
                     "same_capture_comparison", "workload_summary", "source_mapping_receipt",
                     "candidate_audit", "stream_replay", "shock_chart", "shock_comparison")}
    audit_html = (f'<section><h2>Technical detail and evidence</h2>'
                  f'<p class="note">The raw values, scoring method, fitted references and source evidence have not changed.</p>'
                  + _audit(audit_report, fixed_label="Open exact package, feature definitions, calibration and audit details")
                  + "</section>")
    if compact:
        audit_html = _audit(audit_report, fixed_label="Exact evidence and audit record", section_id="audit-panel")
    secondary = (f'<section><h2>Why they were marked</h2>{driver_chart}<p class="note">{breakdown_note} A score contribution is not a causal explanation.</p></section>'
                 f'<h2>Examples to investigate</h2><div class="case-grid">{case_cards or "<p>No feature-level examples are available.</p>"}</div>'
                 f'<section><h2>{_text(normal_title)}</h2>{normal}</section>{group_section}')
    if chart_html:
        secondary = disclose(secondary, "Review examples, score drivers and group checks", "examples-panel")
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_text(context.title)} · REFLEX</title><style>
*{{box-sizing:border-box}} body{{font:16px/1.5 system-ui,-apple-system,sans-serif;background:#f3f6f9;color:#193047;margin:0}}
main{{max-width:860px;margin:auto;padding:14px 12px 36px}} header,section,article{{background:white;border:1px solid #d9e3ea;border-radius:16px;padding:18px;margin:0 0 16px}}
header{{background:#e8f3f2;border-color:#b9d9d6}} h1,h2,h3{{line-height:1.14;margin:0 0 12px}}
h1{{font-size:clamp(1.7rem,5vw,2.4rem);letter-spacing:-.04em}} h2{{font-size:1.3rem}} h3{{font-size:1.13rem}}
p{{margin:8px 0 12px}} .eyebrow{{font-size:.75rem;font-weight:700;letter-spacing:.07em;text-transform:uppercase;color:#467078}}
.hero-number{{font-size:clamp(2rem,9vw,3rem);font-weight:800;line-height:1.05;letter-spacing:-.05em;color:#116b65;margin:15px 0 4px}}
.hero-label{{font-size:1.08rem;font-weight:650}} .quick-example{{font-size:.94rem;background:#f5fbfa;border-radius:8px;padding:8px 10px}} .note,summary{{color:#4a6175}} .caveat{{font-size:.92rem;padding:10px 0 0;border-top:1px solid #c7dbda}}
.bars{{list-style:none;padding:0;margin:12px 0}} .bars li{{margin:0 0 14px}} .bar-label{{display:flex;justify-content:space-between;gap:8px;align-items:baseline}}
.bar-label span{{font-size:.88rem;flex-shrink:0}} .track{{background:#e8edf1;border-radius:5px;height:9px;margin-top:5px}}
.track span{{display:block;background:#167d83;border-radius:5px;height:100%}}
.finding{{font-weight:650}} .observed-values{{list-style:none;padding:0}} .observed-values li{{display:flex;justify-content:space-between;gap:10px;padding:7px 0;border-bottom:1px solid #dbe5ea}} .observed-values strong{{text-align:right}}
.case{{border-color:#d1e0e6}} .case .eyebrow{{margin:0 0 6px}}
.comparison{{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:8px;margin:12px 0}}
.comparison div{{padding:10px;background:#edf4f5;border-radius:9px;min-width:0}} .comparison div+div{{background:#f0f3f7}}
.comparison span{{display:block;font-size:.85rem;color:#465f72;line-height:1.2}} .comparison strong{{display:block;font-size:clamp(1.1rem,4.5vw,1.65rem);line-height:1.2;overflow-wrap:anywhere;margin-top:5px}}
.warning{{border-left:4px solid #b97819;background:#fff8ea;border-radius:8px;padding:12px}}
.audit{{border-top:1px solid #e1e7eb;margin-top:14px;padding-top:12px}}
summary{{cursor:pointer;font-weight:600;font-size:.9rem;min-height:36px;display:list-item}}
pre{{font-size:.75rem;line-height:1.4;white-space:pre-wrap;overflow-wrap:anywhere;max-height:400px;overflow:auto;background:#f2f5f7;padding:10px}}
footer{{color:#445e72;font-size:.9rem;padding:6px 4px}}
.method-link a{{color:#116b65;font-weight:650}} .method-link{{margin-bottom:0}}
.technical h3{{font-size:1.14rem;margin:0 0 8px}} .tech-step{{border-top:1px solid #dde5ea;padding-top:20px;margin-top:20px}}
.tech-step h4{{font-size:1rem;margin:0 0 8px}} .technical-features{{margin:12px 0}} .technical-features dt{{font-weight:700;margin:14px 0 3px}}
.technical-features dt span,.recipe{{font-size:.88rem;color:#4a6175;font-weight:400}} .technical-features dd{{margin:0 0 10px}}
.stages{{list-style:none;padding:0;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}}
.stages li{{padding:10px;background:#f2f6f8;border-radius:8px;min-width:0}} .stages strong{{font-size:1.35rem;display:block;color:#116b65}}
.stages p{{font-size:.87rem;margin:4px 0 0}} .stage-number{{font-size:.75rem;color:#536e7d}}
.candidate-comparison,.contributions,.plain-stat{{padding:0;list-style:none}}
.candidate-comparison li,.contributions li{{display:flex;align-items:center;justify-content:space-between;gap:12px;border-bottom:1px solid #dde6eb;padding:9px 0}}
.candidate-comparison span{{display:block;font-size:.84rem}} .candidate-comparison strong,.contributions strong{{font-variant-numeric:tabular-nums;flex-shrink:0}}
.worked-example{{padding:13px;background:#f6fafb;border:1px solid #dbe8ed;border-radius:12px}}
.formula{{background:#e9f3f3;color:#185d5a;border-radius:8px;padding:10px;font-size:1rem;font-variant-numeric:tabular-nums;overflow-wrap:anywhere;line-height:1.8}}
.plain-stat li{{margin:.4rem 0}} .technical .warning ul{{margin:0;padding-left:18px}}
@media(min-width:640px){{main{{padding:24px 24px 48px}} header,section,article{{padding:24px}} .case-grid{{display:grid;grid-template-columns:1fr 1fr;gap:14px}} .case-grid article{{margin-bottom:0}}}}
.workload-chips{{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0 9px}}
.workload-chips span{{background:#f5fbfa;border-radius:6px;padding:4px 7px;font-size:.83rem}}
.quick-review p{{margin:7px 0}} .quick-review .hero-number{{margin:10px 0 3px}}
.quick-review h1{{font-size:clamp(1.45rem,5vw,2.1rem)}} .quick-review .caveat{{font-size:.83rem}}
.section-disclosure{{background:white;border:1px solid #d9e3ea;border-radius:12px;margin:12px 0;min-width:0}}
.section-disclosure>summary{{font-size:1rem;color:#193047;padding:13px 16px;min-height:44px;font-weight:650;overflow-wrap:anywhere}}
.section-disclosure>section{{border:0;margin:0;min-width:0;padding-top:4px}}
section,article,header,details,li{{min-width:0}} .bar-label span,.observed-values strong{{overflow-wrap:anywhere;max-width:58%}}
@media(max-width:360px){{.bar-label{{flex-wrap:wrap}} header,section,article{{padding:12px}} .quick-review .hero-label{{font-size:1rem}} .workflow-control{{flex-wrap:wrap}}}}
{WORKFLOW_CSS}
{CHART_CSS}
</style></head><body><main>{header_html}
{remaining_charts}
{secondary}
{context_details}
{workflow_html}
{technical_html}
{audit_html}
<footer>{_text(" ".join(report["limitations"]))}</footer></main>{DISCLOSURE_SCRIPT if compact else ""}</body></html>'''


DISCLOSURE_SCRIPT = """<script>(function(){
function reveal(){const id=location.hash.slice(1);if(!id)return;
const target=document.getElementById(id);if(!target)return;
for(let p=target;p;p=p.parentElement)if(p.tagName==="DETAILS")p.open=true;
requestAnimationFrame(()=>target.scrollIntoView({block:"start"}));}
addEventListener("hashchange",reveal);
document.addEventListener("click",e=>{const a=e.target.closest("a[href^='#']");if(a)requestAnimationFrame(reveal);});
if(location.hash)reveal();
})();</script>"""
