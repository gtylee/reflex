"""Render the concise business decision and measured workload without fabricating counters."""

from __future__ import annotations

from typing import Any, Mapping
from html import unescape
import re

from .review_presentation import ReviewDisplayContext, _count, _pct, _text


def _counter(values: Mapping[str, Any], name: str) -> int | None:
    value = values.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"workload_summary.{name} must be a nonnegative integer")
    return value


def _workload(report: Mapping[str, Any], context: ReviewDisplayContext) -> tuple[str, str, str]:
    """Return headline, label and optional secondary metrics from recorded counts.

    A fitted Lens report has point-review counts; grouped incidents, queue
    admissions and abstentions require explicit additional evidence.
    """
    replay = report["replay"]
    workload = report.get("workload_summary")
    if workload is None:
        eligible = replay["observation_count"]
        flags = replay["alert_count"]
        headline = f"{_count(flags)} of {_count(eligible)}"
        label = f"{context.item_plural} marked for review"
        if eligible:
            label += f" ({_pct(flags / eligible)})"
        return headline, label, ""
    eligible = _counter(workload, "eligible")
    if eligible is None:
        raise ValueError("workload_summary must record an eligible denominator")
    flags = _counter(workload, "point_flags")
    if flags is not None and flags > eligible:
        raise ValueError("point_flags cannot exceed the eligible point denominator")
    unit = workload.get("eligible_unit") or context.item_plural
    if flags is None:
        headline, label = _count(eligible), f"eligible {unit}"
    else:
        headline = f"{_count(flags)} of {_count(eligible)}"
        label = f"{unit} marked for review"
        if eligible:
            label += f" ({_pct(flags / eligible)})"
    secondary = (
        ("incident_count", workload.get("incident_unit") or "review incidents"),
        ("queued", workload.get("queued_label") or "in the review queue"),
        ("suppressed", workload.get("suppressed_label") or "suppressed by policy"),
        ("abstained", workload.get("abstained_label") or "not assessed"),
    )
    cards = "".join(f'<span><b>{_count(amount)}</b> {_text(label)}</span>'
                    for key, label in secondary if (amount := _counter(workload, key)) is not None)
    return headline, label, f'<div class="workload-chips">{cards}</div>' if cards else ""


def compact_header(report: Mapping[str, Any], context: ReviewDisplayContext, caption: str,
                   navigation: str, auto_example: str, lead_chart: str = "") -> str:
    """Use the explicit plain-language summary; do not compress truth by truncation."""
    summary = context.quick_summary
    if summary is None:
        raise ValueError("compact header requires a quick summary")
    if not summary.example and auto_example:
        auto_words = len(unescape(re.sub(r"<[^>]+>", " ", auto_example)).split())
        if summary.word_count + len(context.title.split()) + auto_words > 100:
            raise ValueError("quick summary plus recorded native-unit example exceeds 100 business words")
    headline, label, chips = _workload(report, context)
    example = (f'<p class="quick-example">{_text(summary.example)}</p>'
               if summary.example else auto_example)
    action = f'<p><b>What to do:</b> {_text(summary.action)}</p>'
    # For a chart-led report, the reviewer action travels with the headline,
    # so the chart does not push the only actionable guidance off the phone.
    chart_lead = action+lead_chart if lead_chart else ""
    return (
        f'<header class="quick-review"><p class="eyebrow">REFLEX · {_text(caption)}</p>'
        f'<h1>{_text(context.title)}</h1><p>{_text(summary.purpose)}</p>'
        f'<p class="hero-number">{_text(headline)}</p><p class="hero-label">{_text(label)}</p>{chips}{chart_lead}'
        f'<p class="finding">{_text(summary.finding)}</p>'
        f'<p>{_text(summary.normal)}</p>{example}'
        f'{"" if lead_chart else action}'
        f'<p class="caveat">{_text(summary.limit)}</p>{navigation}</header>'
    )
