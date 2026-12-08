"""Lay-facing review cards backed by the exact saved observations."""

from __future__ import annotations

import json
from typing import Any, Mapping

from .review_presentation import ReviewDisplayContext, _text, _count, _label, _display, _comparison_feature


def _bar_rows(rows: list[tuple[str, int, str]], *, label: str) -> str:
    maximum = max((count for _, count, _ in rows), default=0)
    return f'<ul class="bars" aria-label="{_text(label)}">' + "".join(
        f'<li><div class="bar-label"><b>{_text(name)}</b><span>{_text(detail)}</span></div>'
        f'<div class="track" aria-hidden="true"><span style="width:{100 * count / maximum if maximum else 0:.3f}%"></span></div></li>'
        for name, count, detail in rows) + "</ul>"


def _audit(item: Mapping[str, Any], *, fixed_label: str, section_id: str = "") -> str:
    # Keep full precision, evidence IDs and exact source metadata. Raw machine
    # keys stay in the optional audit layer, not the lay review.
    payload = json.dumps(dict(item), indent=2, ensure_ascii=False, default=str)
    wrapper = (f'class="section-disclosure" id="{_text(section_id)}"' if section_id else 'class="audit"')
    return (f'<details {wrapper}><summary>{_text(fixed_label)}</summary>'
            f'<pre>{_text(payload)}</pre></details>')


def _comparison(name: str, item: Mapping[str, Any], metadata: Mapping[str, Any],
                context: ReviewDisplayContext) -> str:
    measure = _comparison_feature(name, context)
    if measure is None:
        return "<p>This uses an internal score, not a measured business quantity. See the method or audit.</p>"
    observed = (item.get("feature_values") or {}).get(measure)
    reference = (item.get("reference_values") or {}).get(measure)
    reference_label = "Typical reference" if context.reference_kind == "historical" else "Recorded comparison"
    return (f'<div class="comparison"><div><span>This {_text(context.item_singular)}</span>'
            f'<strong>{_display(measure, observed, metadata, context)}</strong></div>'
            f'<div><span>{_text(reference_label)}</span><strong>{_display(measure, reference, metadata, context)}</strong></div></div>')


def _exemplar(item: Mapping[str, Any], name: str, count: int, *,
              metadata: Mapping[str, Any], context: ReviewDisplayContext) -> str:
    feature = context.features.get(name)
    label = _label(name, metadata, context)
    title = feature.title if feature else f"Unusual {label.lower()}"
    investigation = feature.investigation if feature else context.reviewer_action
    # Some candidate explanations have no native-unit value/reference. State
    # that gap, never reconstruct or imply observations that were not saved.
    measure = _comparison_feature(name, context)
    observation = (item.get("feature_values") or {}).get(measure)
    reference = (item.get("reference_values") or {}).get(measure)
    missing_reference = ("No fitted historical reference exists for this example."
                         if context.reference_kind == "same_capture" else
                         "No like-for-like reference is recorded for this finding.")
    if measure is None:
        comparison = "<p>This finding uses an internal score; inspect the recorded evidence and method.</p>"
    elif context.reference_kind != "none" and observation is not None and reference is not None:
        comparison = _comparison(name, item, metadata, context)
    else:
        comparison = (_observed_values(item, metadata, context, max_features=1, preferred=measure)
                      + f"<p>{missing_reference}</p>")
    return (f'<article class="case"><p class="eyebrow">{_count(count)} flagged primarily for this reason</p>'
            f'<h3>{_text(title)}</h3>{comparison}'
            f'<p><b>What to check:</b> {_text(investigation)}</p>'
            f'{_audit(item, fixed_label="Case ID, exact values, technical score and source evidence")}</article>')


def _observed_values(item, metadata, context, *, max_features=3, preferred=None):
    """Show only measured values, without implying an unrecorded comparator."""
    values = item.get("feature_values") or {}
    names = [name for name in metadata if name in values
             and _comparison_feature(name, context) == name]
    if preferred in values and _comparison_feature(preferred, context) == preferred:
        names = [preferred] + [name for name in names if name != preferred]
    if not names:
        return "<p>No native-unit values are recorded in the saved example.</p>"
    return '<ul class="observed-values">' + "".join(
        f'<li><span>{_text(_label(name, metadata, context))}</span>'
        f'<strong>{_display(name, values[name], metadata, context)}</strong></li>'
        for name in names[:max_features]) + "</ul>"


def _alternate_cards(report, metadata, context):
    """An unexplained model score is still evidence for review, not a causal driver."""
    return "".join(
        f'<article class="case"><h3>Recorded review finding {index}</h3>'
        f'{_observed_values(item, metadata, context)}'
        + (f'<p>{_text(item["reason"])}</p>' if item.get("reason") else "")
        + f'<p><b>What to check:</b> {_text(context.reviewer_action)}</p>'
        + _audit(item, fixed_label="Exact observation, score and source evidence") + "</article>"
        for index, item in enumerate(report.get("flagged_examples", [])[:3], 1)
    )


def _same_capture_example(report, exemplars, metadata, context):
    """Show explicit same-release comparison, never relabel it historical normal."""
    item = report.get("same_capture_comparison")
    if not item:
        candidates = report.get("unflagged_examples") or []
        item = candidates[0] if candidates else None
    if item is None:
        return "<p>No comparable below-cutoff example is available in this saved capture.</p>"
    return (f'<p>This is an unflagged {_text(context.item_singular)} from the recorded sample, not an estimate '
            'of historically typical behaviour.</p>'
            + _observed_values(item, metadata, context)
            + _audit(item, fixed_label="Exact comparison values and source evidence"))


def _normal_example(report: Mapping[str, Any], exemplars: list[Mapping[str, Any]],
                    metadata: Mapping[str, Any], context: ReviewDisplayContext) -> str:
    """Use only retained, unflagged evidence, preferably comparable to a flagged group."""
    if context.reference_kind != "historical":
        return _same_capture_example(report, exemplars, metadata, context)
    candidates = report.get("comparable_unflagged_examples") or report.get("unflagged_examples") or []
    if not candidates:
        return "<p>No unflagged example is available in this saved review.</p>"
    flagged_groups = {str(item.get("group")) for item in exemplars}
    groups = sorted(report["replay"].get("groups", []), key=lambda row: -row["alert_count"])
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
        values = item.get("feature_values") or {}
        references = item.get("reference_values") or {}
        measure = _comparison_feature(driver, context)
        if measure is None or measure not in values or measure not in references:
            continue
        return (f'<p>This unflagged {_text(context.item_singular)} was compared with the same historical group'
                f' as one of the review examples above. <b>{_text(_label(measure, metadata, context))}:</b></p>'
                f'{_comparison(driver, item, metadata, context)}'
                f'<p>The combined pattern did not meet the review cutoff. That is not proof that everything was fine.</p>'
                f'{_audit(item, fixed_label="Exact values, technical score and source evidence")}')
    for flag in report.get("flagged_examples", []):
        for item in candidates:
            if flag.get("group") != item.get("group"):
                continue
            values = item.get("feature_values") or {}
            references = item.get("reference_values") or {}
            name = next((key for key in metadata if _comparison_feature(key, context) == key and key in values and key in references
                         and key in (flag.get("feature_values") or {})), None)
            if name is not None:
                return (f'<p>This unflagged {_text(context.item_singular)} shares the recorded comparison group '
                        f'with a flagged example. <b>{_text(_label(name, metadata, context))}:</b></p>'
                        + _comparison(name, item, metadata, context)
                        + '<p>This is a comparison, not proof that everything was fine.</p>'
                        + _audit(item, fixed_label="Exact values, score and source evidence"))
    item = candidates[0]
    return (f'<p>The saved report includes an unflagged {_text(context.item_singular)}, but no same-group comparison '
            'with a flagged example. Do not infer a like-for-like contrast.</p>'
            f'{_observed_values(item, metadata, context)}'
            f'{_audit(item, fixed_label="Unflagged example and source evidence")}')




def disclose(content: str, title: str, identifier: str = "") -> str:
    """Keep detailed evidence in an accessible, independently expandable section."""
    if not content:
        return ""
    attr = f' id="{_text(identifier)}"' if identifier else ""
    return (f'<details class="section-disclosure"{attr}><summary>{_text(title)}</summary>'
            f'{content}</details>')
