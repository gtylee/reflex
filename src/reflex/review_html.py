"""Present a REFLEX review report in plain language, with exact audit detail."""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
import json
import math
from typing import Any, Mapping

from .review_workflow import WORKFLOW_CSS, render_workflow
from .review_technical import TechnicalReviewContext, render_technical_walkthrough


@dataclass(frozen=True)
class FeaturePresentation:
    """Domain-owned terminology and optional display-only unit conversion."""

    title: str
    investigation: str
    label: str = ""
    display_unit: str = ""
    units_per_display_unit: float = 1.0
    decimals: int = 1

    def __post_init__(self):
        if not math.isfinite(self.units_per_display_unit) or self.units_per_display_unit <= 0:
            raise ValueError("display conversion must be positive and finite")
        if not 0 <= self.decimals <= 6:
            raise ValueError("display decimals must be between 0 and 6")


@dataclass(frozen=True)
class ReviewDisplayContext:
    """Business context supplied by the application, never inferred from field names."""

    title: str
    purpose: str
    item_plural: str
    item_singular: str
    normal_explanation: str
    reviewer_action: str
    caveat: str
    group_explanation: str
    group_investigation: str
    features: Mapping[str, FeaturePresentation] = field(default_factory=dict)
    technical: TechnicalReviewContext | None = None


def _text(value: Any) -> str:
    return "Not available" if value is None else escape(str(value), quote=True)


def _count(value: int) -> str:
    return f"{value:,}"


def _pct(ratio: float) -> str:
    return f"{ratio:.1%}"


def _label(name: str, metadata: Mapping[str, Any], context: ReviewDisplayContext) -> str:
    feature = context.features.get(name)
    return feature.label if feature and feature.label else metadata.get(name, {}).get("label") or name


def _display(name: str, value: Any, metadata: Mapping[str, Any], context: ReviewDisplayContext) -> str:
    if value is None:
        return "Not available"
    feature = context.features.get(name)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return _text(value)
    raw = float(value)
    if not math.isfinite(raw):
        return "Not available"
    divisor = feature.units_per_display_unit if feature else 1.0
    decimals = feature.decimals if feature else 2
    unit = feature.display_unit if feature and feature.display_unit else metadata.get(name, {}).get("unit", "")
    display = f"{raw / divisor:,.{decimals}f}".rstrip("0").rstrip(".") if decimals else f"{raw / divisor:,.0f}"
    return _text(f"{display} {unit}".strip())


def _group_name(group: str, order: Mapping[str, int]) -> str:
    return f"Comparison group {order[group]}" if group in order else "Comparison group"


def _bar_rows(rows: list[tuple[str, int, str]], *, label: str) -> str:
    maximum = max((count for _, count, _ in rows), default=0)
    return f'<ul class="bars" aria-label="{_text(label)}">' + "".join(
        f'<li><div class="bar-label"><b>{_text(name)}</b><span>{_text(detail)}</span></div>'
        f'<div class="track" aria-hidden="true"><span style="width:{100 * count / maximum if maximum else 0:.3f}%"></span></div></li>'
        for name, count, detail in rows) + "</ul>"


def _audit(item: Mapping[str, Any], *, fixed_label: str) -> str:
    # Keep full precision, evidence IDs and exact source metadata. Raw machine
    # keys stay in the optional audit layer, not the lay review.
    payload = json.dumps(dict(item), indent=2, ensure_ascii=False, default=str)
    return (f'<details class="audit"><summary>{_text(fixed_label)}</summary>'
            f'<pre>{_text(payload)}</pre></details>')


def _comparison(name: str, item: Mapping[str, Any], metadata: Mapping[str, Any],
                context: ReviewDisplayContext) -> str:
    observed = (item.get("feature_values") or {}).get(name)
    reference = (item.get("reference_values") or {}).get(name)
    return (f'<div class="comparison"><div><span>This {_text(context.item_singular)}</span>'
            f'<strong>{_display(name, observed, metadata, context)}</strong></div>'
            f'<div><span>Typical reference</span><strong>{_display(name, reference, metadata, context)}</strong></div></div>')


def _exemplar(item: Mapping[str, Any], name: str, count: int, *,
              metadata: Mapping[str, Any], context: ReviewDisplayContext) -> str:
    feature = context.features.get(name)
    label = _label(name, metadata, context)
    title = feature.title if feature else f"Unusual {label.lower()}"
    investigation = feature.investigation if feature else context.reviewer_action
    # Some candidate explanations have no native-unit value/reference. State
    # that gap, never reconstruct or imply observations that were not saved.
    observation = (item.get("feature_values") or {}).get(name)
    reference = (item.get("reference_values") or {}).get(name)
    comparison = (_comparison(name, item, metadata, context)
                  if observation is not None and reference is not None else
                  "<p>Native-unit comparison is unavailable in the saved report.</p>")
    return (f'<article class="case"><p class="eyebrow">{_count(count)} flagged primarily for this reason</p>'
            f'<h3>{_text(title)}</h3>{comparison}'
            f'<p><b>What to check:</b> {_text(investigation)}</p>'
            f'{_audit(item, fixed_label="Case ID, exact values, technical score and source evidence")}</article>')


def _normal_example(report: Mapping[str, Any], exemplars: list[Mapping[str, Any]],
                    metadata: Mapping[str, Any], context: ReviewDisplayContext) -> str:
    """Use only retained, unflagged evidence, preferably comparable to a flagged group."""
    candidates = report.get("comparable_unflagged_examples") or report.get("unflagged_examples") or []
    if not candidates:
        return "<p>No unflagged example is available in this saved review.</p>"
    flagged_groups = {str(item.get("group")) for item in exemplars}
    groups = sorted(report["replay"]["groups"], key=lambda row: -row["alert_count"])
    for group in groups:
        name = group["group"]
        suitable = [item for item in candidates if item.get("group") == name]
        matching_flags = [item for item in exemplars if item.get("group") == name]
        if not suitable or not matching_flags or str(name) not in flagged_groups:
            continue
        # Pick the lowest stored score from the comparable group, not the
        # example closest to the threshold, and use the same main feature.
        item = min(suitable, key=lambda row: row.get("score", float("inf")))
        driver = matching_flags[0]["principal_driver"]
        return (f'<p>This unflagged {_text(context.item_singular)} was compared with the same historical group'
                f' as one of the review examples above. <b>{_text(_label(driver, metadata, context))}:</b></p>'
                f'{_comparison(driver, item, metadata, context)}'
                f'<p>The combined pattern did not meet the review cutoff. That is not proof that everything was fine.</p>'
                f'{_audit(item, fixed_label="Exact values, technical score and source evidence")}')
    item = candidates[0]
    return (f'<p>The saved report includes an unflagged {_text(context.item_singular)}, but no same-group comparison '
            'with a flagged example. Do not infer a like-for-like contrast.</p>'
            f'{_audit(item, fixed_label="Unflagged example and source evidence")}')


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
        context = ReviewDisplayContext(
            title=lens["goal"], purpose="Review unusual observations in historical data.",
            item_plural="observations", item_singular="observation",
            normal_explanation="The fitted reference describes expected patterns from earlier data.",
            reviewer_action="Inspect the linked source evidence and confirm whether review is warranted.",
            caveat="A flag is not proof of a problem.",
            group_explanation="These groups compare observations using the recorded grouping rule.",
            group_investigation="Check whether the historical comparison is appropriate for this group.")
    metadata = {row["name"]: row for row in report.get("feature_metadata", [])}
    groups = replay["groups"]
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
                      "Each flag is counted once, under the largest contributor to its review score.")
    group_chart = _bar_rows([
        (_group_name(str(row["group"]), order), row["alert_count"],
         f'{_count(row["alert_count"])} of {_count(row["row_count"])} · {_pct(row["observed_alert_rate"])}')
        for row in groups], label="Review frequency by similar-pattern group")
    warnings = [row for row in report["calibration"]["groups"] if row.get("warning")]
    warning_copy = "".join(
        f'<p><b>{_group_name(str(row["group"]), order)} was marked much more often than planned.</b> '
        f'When the review cutoff was set using earlier data, {_count(row["alert_count"])} of '
        f'{_count(row["row_count"])} were marked ({_pct(row["observed_rate"])}; overall '
        f'target {_pct(row["requested_pooled_rate"])}). This does not establish that this group has more problems.</p>'
        for row in warnings)
    group_warning = (f'<aside class="warning">{warning_copy}<p><b>Next check:</b> '
                     f'{_text(context.group_investigation)}</p></aside>' if warnings else "")
    exemplars = report.get("flagged_examples_by_driver", [])
    case_cards = "".join(_exemplar(item, item["principal_driver"], drivers[item["principal_driver"]],
                                  metadata=metadata, context=context) for item in exemplars)
    normal = _normal_example(report, exemplars, metadata, context)
    total = replay["observation_count"]
    flagged = replay["alert_count"]
    rate = replay["observed_alert_rate"]
    reason_labels = [_label(row["feature"], metadata, context).lower() for row in nonzero[:3]]
    top_reasons = (", ".join(reason_labels[:-1]) + " and " + reason_labels[-1]
                   if len(reason_labels) > 1 else (reason_labels[0] if reason_labels else ""))
    why = (f"The most common reasons were {_text(top_reasons)}." if top_reasons
           else "The saved report does not identify individual reasons for review.")
    top_comparison = ""
    if exemplars:
        first = exemplars[0]
        name = first["principal_driver"]
        observed = (first.get("feature_values") or {}).get(name)
        reference = (first.get("reference_values") or {}).get(name)
        if observed is not None and reference is not None:
            top_comparison = (
                f'<p class="quick-example">For example, {_text(_label(name, metadata, context).lower())}: '
                f'<b>{_display(name, observed, metadata, context)}</b> versus '
                f'<b>{_display(name, reference, metadata, context)}</b> for the historical comparison.</p>')
    technical_html = (render_technical_walkthrough(report, context.technical)
                      if context.technical else "")
    method_link = '<p class="method-link"><a href="#method">Read how the lens works ↓</a></p>' if context.technical else ""
    workflow_html = render_workflow(report)
    workflow_links = " · ".join(
        f'<a href="#{key}">{label}</a>' for key, label in
        (("ontology", "View ontology"), ("bau", "Play ongoing demo")) if report.get(key))
    if workflow_links:
        method_link += f'<p class="method-link">{workflow_links}</p>'
    # A compact complete audit section, including recipes, raw split and
    # calibration counts, package identity, and zero-spread decisions.
    audit_report = {key: report.get(key) for key in
                    ("lens", "source_fingerprint", "feature_metadata", "data_splits",
                     "candidate_selection", "fit_diagnostics", "calibration", "replay",
                     "flag_drivers", "limitations", "reviewer_verdicts", "ontology", "bau")}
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
@media(max-width:360px){{.bar-label{{flex-wrap:wrap}} header,section,article{{padding:14px}}}}
{WORKFLOW_CSS}
</style></head><body><main><header><p class="eyebrow">REFLEX · Historical review</p><h1>{_text(context.title)}</h1>
<p>{_text(context.purpose)}</p><p class="hero-number">{_count(flagged)} of {_count(total)}</p>
<p class="hero-label">{_text(context.item_plural)} worth reviewing ({_pct(rate)})</p>
<p>{_text(context.normal_explanation)} {why}</p>{top_comparison}<p><b>What to do:</b> {_text(context.reviewer_action)}</p>
<p class="caveat">{_text(context.caveat)}</p>{method_link}</header>
<section><h2>Why they were marked</h2>{driver_chart}<p class="note">{breakdown_note}</p></section>
<h2>Examples to investigate</h2><div class="case-grid">{case_cards or '<p>No feature-level examples are available.</p>'}</div>
<section><h2>What an unflagged case looks like</h2>{normal}</section>
<section><h2>Does one group get more reviews?</h2><p>{_text(context.group_explanation)}</p>{group_chart}{group_warning}</section>
{workflow_html}
{technical_html}
<section><h2>Technical detail and evidence</h2><p class="note">For validation and audit. The raw values, scoring method, fitted references and source evidence have not changed.</p>
{_audit(audit_report, fixed_label="Open full package, feature definitions, calibration and audit details")}</section>
<footer>{_text(" ".join(report["limitations"]))}</footer></main></body></html>'''
