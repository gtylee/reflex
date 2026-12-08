"""Render both recorded completed-hour review questions in one honest market report."""
from __future__ import annotations

import argparse
from html import escape
from dataclasses import replace
import json
from pathlib import Path
from reflex.review_html import render_lens_review_html
from shock_demo import _display,_extension,enrich
from reframe_forecast import enrich as enrich_forecast


def _forecast_section(report):
    """Use saved comparison data, not hand-written results or a new prospective claim."""
    diag=report["fit_diagnostics"];revision=diag["staging_revision"]
    rows=diag["candidate_comparison_and_cost"]
    names={"median-v1":"Historical median","context-v1":"Recent variability and move","signature-v1":"Context + signature"}
    table="".join(
        f'<div style="border:1px solid #d8e2e9;border-radius:8px;padding:12px;margin:8px 0">'
        f'<h3>{escape(names[r["candidate"]])}</h3><p><b>{r["heldback_flags"]} held-back flags</b> · '
        f'{1000*r["raw_score_latency"]["median_ms"]:.2f} µs raw score per hour</p>'
        f'<p class="note">Selection loss {r["selection_unpenalized_log_mae"]:.6f}; penalized '
        f'{r["selection_penalized_log_mae"]:.8f}; held-back loss {r["heldback_balanced_log_mae"]:.6f}.</p></div>'
        for r in rows)
    examples=report.get("flagged_examples_by_driver",[])
    example=""
    if examples:
        item=examples[0]
        observed=item["feature_values"]["observed_rv_bps"]
        reference=item["reference_values"]["observed_rv_bps"]
        example=(f'<p><b>A concrete review lead:</b> {escape(item["subject"])} at '
                 f'{escape(item["window_start"])}. Completed second-half variability {observed:.1f} bp '
                 f'versus {reference:.1f} bp fitted reference; score {item["score"]:.3f} '
                 f'above cutoff {item["threshold"]:.3f}. This is a completed forecast error, '
                 'not a forecast of the next market move.</p>')
    return (
        '<section id="forecast-comparison"><p class="eyebrow">A different question · completed forecast error</p>'
        '<h2>Do signatures add useful evidence to simple context?</h2>'
        '<p>A first experiment reviews how far the second half-hour’s realized variability exceeded a reference '
        'learned from the first half-hour. It is not a detector of sustained economic regimes, and the actual flag '
        'is observed only when the second half-hour is complete.</p>'
        f'<p><b>Simple context flagged {revision["context_flags"]} of {report["replay"]["observation_count"]} held-back hours. '
        f'All {revision["signature_flags"]} signature flags were already in that queue '
        f'({revision["signature_only"]} additional flags).</b> The original predeclared selection criterion slightly '
        'favored the signature after its 1% complexity surcharge; the simple context-only candidate is now '
        'staged for human review, not promoted automatically.</p>'
        +example+table+
        '<p class="note">Loss = equal-market-weighted median absolute error of log1p(realized second-half bp); '
        'lower loss is better as a variability-reference diagnostic, not anomaly accuracy. Raw score timing excludes '
        'feature extraction and durable Reaction writes. Models and cutoffs were frozen before this recorded holdout. '
        'But staging the cheaper model now uses the archived holdout evidence, so an untouched later period and human '
        'review are needed before making a comparative acceptance claim.</p>'
        '<h3>Why the next experiment is different</h3><p>The persistent-volatility study below asks whether whole-hour '
        'realized price variability is elevated above a rolling past-only reference and remains elevated. It separately '
        'records onset, repeated flags, recovery and missing-data censoring, rather than treating forecast errors as regimes.</p></section>'
    )


def combined(forecast,shock,out):
    forecast_path=forecast/"review-report.json";shock_path=shock/"review-report.json"
    f=json.loads(forecast_path.read_text());s=json.loads(shock_path.read_text())
    enrich(s);enrich_forecast(f)
    revision=f["fit_diagnostics"]["staging_revision"]
    context=_display(s)
    context=replace(context,material_finding=(
        f"Signature added {revision['signature_only']} new flags beyond simple half-hour context; "
        +context.material_finding
    ))
    html=render_lens_review_html(s,context=context)
    html=html.replace("</header>","</header>"+_forecast_section(f)+_extension(s),1)
    out.write_text(html)
    return out

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--forecast",type=Path,required=True);p.add_argument("--shock",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    args=p.parse_args();print(combined(args.forecast,args.shock,args.out))
