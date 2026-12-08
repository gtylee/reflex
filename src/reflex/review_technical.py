"""Explain recorded lens mathematics and validation evidence without inventing semantics."""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
import math
from typing import Any, Mapping


@dataclass(frozen=True)
class TechnicalReviewContext:
    """Method-specific explanation supplied by the application owning the lens.

    Numeric results and feature recipes still come from the exact saved report.
    A context is not a replacement for the package's fitted parameters.
    """

    source_explanation: str
    split_explanation: str
    candidate_labels: Mapping[str, str]
    candidate_comparison: str
    grouping_explanation: str
    scaling_explanation: str
    score_explanation: str
    cutoff_explanation: str
    limitations: str
    feedback_explanation: str
    score_decomposition: str | None = None
    zero_scale_explanations: Mapping[str, str] = field(default_factory=dict)


def _text(value: Any) -> str:
    return escape(str(value), quote=True) if value is not None else "Not recorded"


def _num(value: Any, decimals: int = 4) -> str:
    if isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value):
        return f"{value:,.{decimals}f}".rstrip("0").rstrip(".") if decimals else f"{value:,.0f}"
    return "Not recorded"


def _pct(value: Any) -> str:
    if isinstance(value, (float, int)) and math.isfinite(value):
        return f"{value:.1%}"
    return "Not recorded"


def _narrative(title: str, explanation: str, contents: str = "") -> str:
    return (f'<div class="tech-step"><h3>{_text(title)}</h3>'
            f'<p>{_text(explanation)}</p>{contents}</div>')


def _features(report: Mapping[str, Any]) -> str:
    rows = report.get("feature_metadata", [])
    if not rows:
        return "<p>Feature metadata was not supplied for this report.</p>"
    return '<dl class="technical-features">' + "".join(
        f'<dt>{_text(row.get("label") or row["name"])} <span>· {_text(row.get("unit"))}</span></dt>'
        f'<dd>{_text(row.get("description"))}<br><span class="recipe">'
        f'Source calculation: {_text(row.get("source_recipe"))}</span></dd>' for row in rows
    ) + "</dl>"


def _splits(report: Mapping[str, Any]) -> str:
    splits = report.get("data_splits", {})
    if report.get("lens", {}).get("fitted_package") is False:
        count = report.get("replay", {}).get("observation_count")
        return (f"<p>No historical fitting, candidate-selection block or calibration is recorded. "
                f"The saved rule review covers {_num(count, 0)} eligible observations.</p>")
    fit = (splits.get("fit") or {}).get("fit_row_count")
    selection = (splits.get("selection") or {}).get("selection_row_count")
    calibration = (splits.get("calibration") or {}).get("calibration_row_count")
    holdout = report.get("replay", {}).get("observation_count")
    stages = (
        ("1", fit, "Fit", "Learn each candidate using the first training block."),
        ("2", selection, "Select", "Compare the candidates on later training cases."),
        ("3", calibration, "Calibrate", "Use a separate later block to set the review cutoff."),
        ("4", holdout, "Held back", "Replay only after the model and cutoff are frozen."),
    )
    cards = "".join(
        f'<li><span class="stage-number">{number}</span><strong>{_num(count, 0)}</strong>'
        f'<b>{_text(label)}</b><p>{_text(description)}</p></li>'
        for number, count, label, description in stages)
    refit_note = ""
    if report.get("report_format") == "reflex.lens-review.v1" and isinstance(fit, int) and isinstance(selection, int):
        refit_note = (f"<p>The winning candidate is refitted on the combined "
                      f"<strong>{_num(fit + selection, 0)}</strong> training cases before calibration. "
                      "Held-back cases are never used to choose the model or set its cutoff.</p>")
    return f'<ol class="stages">{cards}</ol>{refit_note}'


def _candidates(report: Mapping[str, Any], context: TechnicalReviewContext) -> str:
    selection = report.get("candidate_selection", {})
    chosen = selection.get("selected_candidate")
    rows = selection.get("candidates", [])
    if not rows:
        return "<p>Candidate-comparison values were not recorded.</p>"
    cards = "".join(
        f'<li><div><b>{_text(context.candidate_labels.get(row.get("candidate_ref"), row.get("candidate_ref")))}</b>'
        f'<span class="note">{"Selected" if row.get("candidate_ref") == chosen else "Not selected"}</span></div>'
        f'<strong>{_num(row.get("loss"))}</strong></li>' for row in rows
    )
    return f'<ul class="candidate-comparison">{cards}</ul>'


def _zero_scales(report: Mapping[str, Any], context: TechnicalReviewContext) -> str:
    decisions = report.get("fit_diagnostics", {}).get("feature_scale_decisions", {})
    labels = {row["name"]: row.get("label") or row["name"]
              for row in report.get("feature_metadata", [])}
    units = {row["name"]: row.get("unit", "") for row in report.get("feature_metadata", [])}
    items = []
    for name, row in decisions.items():
        if row.get("robust_spread") != 0:
            continue
        explanation = context.zero_scale_explanations.get(name) or (
            "A zero-spread decision was recorded; inspect the fitted artifact before changing it.")
        items.append(
            f'<li><b>{_text(labels.get(name, name))}</b>: measured robust spread was zero. '
            f'Used scale <b>{_num(row.get("scale_used"))}</b> in the recorded unit ({_text(units.get(name))}). '
            f'({_text(str(row.get("decision", "")).replace("_", " "))}). '
            f'{_text(explanation)}</li>')
    return f'<div class="warning"><ul>{"".join(items)}</ul></div>' if items else ""


def _worked_example(report: Mapping[str, Any], context: TechnicalReviewContext) -> str:
    if context.score_decomposition != "mean_absolute_normalized_distance":
        return ""
    exemplars = report.get("flagged_examples_by_driver", [])
    if not exemplars:
        return "<p>No saved decomposed score is available for a numerical example.</p>"
    item = exemplars[0]
    observed = item.get("feature_values") or {}
    references = item.get("reference_values") or {}
    scales = (item.get("reference_details") or {}).get("scales") or {}
    contributions = {row["feature"]: row["contribution"] for row in item.get("feature_contributions", [])}
    metadata = {row["name"]: row for row in report.get("feature_metadata", [])}
    names = tuple(metadata)
    score = item.get("score")
    name = item.get("principal_driver")
    if (not names or name not in names or set(contributions) != set(names)
            or not isinstance(score, (float, int))
            or not math.isfinite(score)
            or not math.isclose(math.fsum(contributions.values()), score, rel_tol=1e-9, abs_tol=1e-12)):
        return "<p>The saved example lacks a complete additive score decomposition.</p>"
    # Recompute only this display check, from exact recorded values. Do not
    # claim a formula applies if the archived candidate explanation disagrees.
    try:
        gaps = {key: abs(observed[key] - references[key]) / scales[key] for key in names}
        if any(not math.isclose(gaps[key] / len(names), contributions[key],
                                rel_tol=1e-9, abs_tol=1e-12) for key in names):
            return "<p>The saved inputs do not reconcile to this decomposition.</p>"
    except (KeyError, TypeError, ZeroDivisionError):
        return "<p>The saved example lacks the feature reference or scale needed to check this formula.</p>"
    feature = metadata[name]
    unit = feature.get("unit", "")
    num_features = len(names)
    rows = "".join(
        f'<li><span>{_text(metadata[key].get("label") or key)}</span>'
        f'<strong>{_num(contributions[key], 5)}</strong></li>'
        for key in sorted(names, key=lambda key: -contributions[key])
    )
    threshold = item.get("threshold")
    if not isinstance(threshold, (int, float)) or not math.isfinite(threshold) or not score > threshold:
        return "<p>The recorded example does not establish a score above its cutoff.</p>"
    return (
        f'<div class="worked-example" id="worked-example"><h4>Worked example: {_text(feature.get("label") or name)}</h4>'
        f'<p>Use the first flagged example above and its assigned reference. The observed value '
        f'was <strong>{_num(observed[name])} {_text(unit)}</strong>; the reference was '
        f'<strong>{_num(references[name])} {_text(unit)}</strong>. Its fitted scale was '
        f'{_num(scales[name])} {_text(unit)}.</p>'
        f'<div class="formula">|{_num(observed[name])} − {_num(references[name])}| '
        f'÷ {_num(scales[name])} ≈ {_num(gaps[name], 5)}<br>'
        f'{_num(gaps[name], 5)} ÷ {num_features} ≈ {_num(contributions[name], 5)}</div>'
        f'<p>The first line turns the raw difference into a common scale. Dividing by '
        f'{num_features} gives this feature’s contribution to the final average. '
        f'Here is the contribution from every feature, using the saved calculation:</p>'
        f'<ul class="contributions">{rows}</ul>'
        f'<div class="formula">Sum of all contributions ≈ <strong>{_num(score, 5)}</strong></div>'
        f'<p>The full score is {_num(score, 5)} and the recorded cutoff is {_num(threshold, 5)}. '
        'The score exceeds the cutoff, so the case was flagged. The numbers shown are rounded; '
        'the exact inputs and contributions remain in the case audit.</p></div>'
    )


def _cutoff(report: Mapping[str, Any]) -> str:
    calibration = report.get("calibration", {})
    replay = report.get("replay", {})
    threshold = calibration.get("threshold")
    if threshold is None:
        # Archived report versions stored the exact cutoff in observations
        # only. Use it only if all retained values agree.
        examples = [item for key in ("flagged_examples_by_driver", "flagged_examples", "unflagged_examples")
                    for item in report.get(key, []) if item.get("threshold") is not None]
        cutoffs = {item["threshold"] for item in examples}
        if len(cutoffs) == 1:
            threshold = next(iter(cutoffs))
    count = calibration.get("row_count")
    flags = calibration.get("actual_alert_count")
    if report.get("lens", {}).get("fitted_package") is False:
        return (f'<p>Recorded rule cutoff: <strong>{_num(threshold, 5)}</strong>.</p>'
                '<p>No empirical calibration or historical review-budget target was recorded.</p>')
    actual_rate = flags / count if isinstance(count, int) and count and isinstance(flags, int) else None
    return (
        f'<p>Recorded cutoff: <strong>{_num(threshold, 5)}</strong>. Target review rate: '
        f'<strong>{_pct(calibration.get("requested_pooled_rate"))}</strong>.</p>'
        f'<ul class="plain-stat"><li>Calibration: <strong>{_num(flags, 0)} of {_num(count, 0)}</strong>'
        f' ({_pct(actual_rate)}).</li><li>Held-back replay: '
        f'<strong>{_num(replay.get("alert_count"), 0)} of {_num(replay.get("observation_count"), 0)}</strong>'
        f' ({_pct(replay.get("observed_alert_rate"))}).</li></ul>'
        '<p>A review-budget target is not a predicted error rate. A fixed cutoff can flag a different '
        'share when the later case mix changes.</p>')


def _group_concentration(report: Mapping[str, Any]) -> str:
    cal = report.get("calibration", {})
    holdout = {row["group"]: row for row in report.get("replay", {}).get("groups", [])}
    warnings = []
    if not cal.get("groups"):
        return "<p>Calibration group diagnostics were not recorded.</p>"
    for group in cal.get("groups", []):
        if not group.get("warning"):
            continue
        later = holdout.get(group["group"])
        replay = (f'In held-back cases it flagged {_num(later["alert_count"], 0)} of '
                  f'{_num(later["row_count"], 0)} ({_pct(later["observed_alert_rate"])}).'
                  if later else "No held-back group counts were recorded for this group.")
        warnings.append(
            f'<p><b>{_text(group["group"])}</b>: calibration flagged '
            f'{_num(group["alert_count"], 0)} of {_num(group["row_count"], 0)} '
            f'({_pct(group["observed_rate"])}) against the pooled '
            f'{_pct(group["requested_pooled_rate"])} target. {replay}</p>')
    if not warnings:
        return "<p>No recorded calibration group exceeded the configured warning threshold.</p>"
    return ('<div class="warning">' + "".join(warnings)
            + '<p>This is a diagnostic about review concentration, not evidence of a higher true anomaly rate. '
            'Review the group’s cases before changing the model or cutoff.</p></div>')


def _display_diagnostic(value: Any) -> str:
    if isinstance(value, float) and math.isfinite(value):
        return format(value, ".5g")
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value:,}"
    return _text(value)


def render_candidate_diagnostics(report: Mapping[str, Any], *, key: str = "candidate_diagnostics",
                                 heading: str = "Other approaches we compared") -> str:
    """Optional staged alternatives, kept separate from the approved winner."""
    diagnostics = report.get(key)
    if not diagnostics:
        return ""
    columns = (
        ("selection_proxy", "Selection measure"),
        ("calibration_reviews", "Reviews in calibration"),
        ("heldback_reviews", "Reviews in held-back data"),
        ("overlap_with_approved", "Same reviews as approved model"),
        ("fit_seconds", "Fit time (seconds)"),
        ("score_ms_per_case", "Score time (ms per observation)"),
    )
    rows = []
    for row in diagnostics.get("rows", []):
        stats = "".join(
            f'<li><span>{_text(label)}</span><strong>{_display_diagnostic(row[key])}</strong></li>'
            for key, label in columns if key in row and row[key] is not None)
        note = f'<p>{_text(row["note"])}</p>' if row.get("note") else ""
        rows.append(f'<div class="tech-step"><h4>{_text(row["label"])}</h4>'
                    f'<ul class="observed-values">{stats}</ul>{note}</div>')
    return (f'<div class="candidate-diagnostics"><h3>{_text(heading)}</h3>'
            f'<p>{_text(diagnostics.get("summary"))}</p>'
            '<p class="note">These are separately recorded diagnostics, not automatic changes to the approved model.</p>'
            + "".join(rows) + "</div>")



def render_technical_walkthrough(report: Mapping[str, Any], context: TechnicalReviewContext) -> str:
    """Render an open, readable technical layer between business review and raw audit."""
    fitted = report.get("lens", {}).get("fitted_package") is not False
    split_heading = "2. Learn, select, calibrate, then replay" if fitted else "2. What historical data was available"
    candidate_heading = "3. Why this candidate won" if fitted else "3. Why this rule was used"
    verdict_count = len(report.get("reviewer_verdicts", []))
    feedback = (f"<p>{verdict_count:,} reviewer verdicts are included in this saved report.</p>"
                if verdict_count else "<p>No reviewer verdicts have been recorded in this saved report.</p>")
    return (
        '<section class="technical" id="method"><p class="eyebrow">Method · validation · interpretation</p>'
        '<h2>How REFLEX actually works</h2>'
        + _narrative("1. What goes into the lens", context.source_explanation, _features(report))
        + _narrative(split_heading, context.split_explanation, _splits(report))
        + _narrative(candidate_heading, context.candidate_comparison, _candidates(report, context)
                     + render_candidate_diagnostics(report)
                     + render_candidate_diagnostics(report, key="feature_ablation",
                                                    heading="What if we remove overlapping measurements?"))
        + _narrative("4. Compare to ordinary peer patterns", context.grouping_explanation)
        + _narrative("5. Put different features on a common scale", context.scaling_explanation,
                     _zero_scales(report, context))
        + _narrative("6. Calculate the score", context.score_explanation, _worked_example(report, context))
        + _narrative("7. Translate a score into a review decision", context.cutoff_explanation, _cutoff(report))
        + _narrative("8. Check that one group does not dominate review",
                     "A pooled review target is not a requirement that every group has identical rates.",
                     _group_concentration(report))
        + _narrative("9. Where the evidence stops", context.limitations)
        + _narrative("10. Learn from human review", context.feedback_explanation, feedback)
        + "</section>"
    )
