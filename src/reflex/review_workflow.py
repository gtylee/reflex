"""Render ontology evidence and recorded BAU receipt playback in a lens review."""

from __future__ import annotations

from html import escape
from typing import Any, Mapping
from .review_cards import disclose


def _text(value: Any) -> str:
    return escape(str(value), quote=True) if value is not None else "Not recorded"


def _count(value: Any) -> str:
    return f"{value:,}" if isinstance(value, int) and not isinstance(value, bool) else _text(value)


def _ontology(ontology: Mapping[str, Any]) -> str:
    facts = "".join(f'<li><span>{_text(item["label"])}</span><strong>{_text(item["value"])}</strong></li>'
                    for item in ontology.get("facts", []))
    mappings = "".join(
        f'<div class="workflow-mapping"><h4>{_text(item["source"])}</h4>'
        f'<p>{_text(item["meaning"])}</p><p class="note">{_text(item["relationship"])}</p>'
        f'<span class="workflow-tag">{_text(item["status"])}</span></div>'
        for item in ontology.get("mappings", []))
    derived = "".join(
        f'<li><b>{_text(item["label"])}</b> ({_text(item["unit"])})<br>'
        f'<span class="note">{_text(item["recipe"])}</span></li>'
        for item in ontology.get("derived_features", []))
    return (
        '<section id="ontology" class="workflow"><p class="eyebrow">Source → meaning → feature</p>'
        '<h2>What REFLEX knows about the data</h2>'
        f'<p>{_text(ontology.get("source"))}</p>'
        '<h3>Measured source facts</h3>'
        f'<ul class="workflow-facts">{facts or "<li>No measured facts recorded.</li>"}</ul>'
        '<h3>How the source fields are interpreted</h3>'
        '<p class="note">These mappings are the recorded interpretation used by the lens. '
        'Source facts and inferred or approved meanings are not the same thing.</p>'
        f'{mappings or "<p>No semantic mappings recorded.</p>"}'
        '<h3>How the source becomes lens features</h3>'
        f'<ul class="workflow-derived">{derived or "<li>No feature lineage recorded.</li>"}</ul>'
        f'<p class="note">{_text(ontology.get("limitations"))}</p></section>')


def _batch(batch: Mapping[str, Any], completed_label: str, index: int, grain: str) -> str:
    metrics = [
        ("New input records", batch.get("source_records")),
        (completed_label, batch.get("completed_cases")),
        ("Review flags", batch.get("reviews")),
    ]
    if grain == "case" or batch.get("open_cases"):
        metrics.insert(2, ("Open cases", batch.get("open_cases")))
    if "real_activity_records" in batch:
        metrics.insert(1, ("New real activity records", batch["real_activity_records"]))
    cards = "".join(f'<div><span>{_text(name)}</span><strong>{_count(value)}</strong></div>'
                    for name, value in metrics)
    new_reviews = "".join(f'<li><b>{_text(item["label"])}</b><br>'
                          f'{_text(item["reason"])}</li>'
                          for item in batch.get("new_reviews", []))
    return (
        f'<div class="workflow-batch" data-batch="{index}"><h3>{_text(batch["label"])}</h3>'
        f'<p>{_text(batch.get("note"))}</p><div class="workflow-metrics">{cards}</div>'
        f'<p class="note">Source checkpoint: <b>{_count(batch.get("cursor"))}</b> · '
        f'Review checkpoint: <b>{_count(batch.get("decision_cursor"))}</b></p>'
        '<h4>New cases or observations in the review queue</h4>'
        f'<ul class="workflow-derived">{new_reviews or "<li>No new flags in this batch.</li>"}</ul></div>')


def _bau(bau: Mapping[str, Any]) -> str:
    batches = bau.get("batches", [])
    grain = str(bau.get("observation_grain", "case"))
    rendered = "".join(_batch(batch, str(bau.get("completed_label", "Completed cases")), index, grain)
                       for index, batch in enumerate(batches, 1))
    progress_note = ("New input records are counted per batch; completed and review counts accumulate."
                     + (" Open cases show what remains unfinished." if grain == "case" else ""))
    if bau.get("batch_match") is True:
        match = "Streaming results matched the independent batch reference."
    elif bau.get("batch_match") is False:
        match = "Streaming results did not match the independent batch reference."
    else:
        match = "No independent batch comparison recorded."
    cursor_note = (f'<p class="note">{_text(bau["cursor_note"])}</p>' if bau.get("cursor_note") else "")
    # The buttons reveal actual stored receipt snapshots. Without JavaScript all
    # receipt cards remain visible in arrival order; no event is simulated here.
    return (
        '<section id="bau" class="workflow"><p class="eyebrow">Recorded ongoing workflow</p>'
        '<h2>Watch new data arrive</h2>'
        f'<p>{_text(bau.get("description"))}</p>'
        '<p><b>This is playback of a real recorded demo run, not a live service.</b> '
        'Advance the release batches to see the saved checkpoint and review queue change. '
        f'{_text(progress_note)}</p>'
        '<div id="workflow-playback">'
        '<div class="workflow-control" hidden><button type="button" data-reset>Start over</button>'
        '<span data-progress aria-live="polite"></span><button type="button" data-next>Next batch →</button></div>'
        f'{rendered or "<p>No recorded batches available.</p>"}</div>'
        f'<p class="workflow-result"><b>{_text(match)}</b><br>Runtime LLM calls: '
        f'{_count(bau.get("runtime_model_calls"))} · External actions: '
        f'{"None" if bau.get("external_actions") is False else _text(bau.get("external_actions"))}</p>'
        f'{cursor_note}<p class="note">{_text(bau.get("limitations"))}</p></section>'
        """<script>(function(){
const root=document.getElementById("workflow-playback");
if(!root)return;
const rows=Array.from(root.querySelectorAll("[data-batch]"));
if(!rows.length)return;
const controls=root.querySelector(".workflow-control");
const next=controls.querySelector("[data-next]"),reset=controls.querySelector("[data-reset]");
const progress=controls.querySelector("[data-progress]");
let active=0;
function show(){rows.forEach((r,i)=>r.hidden=i!==active);
progress.textContent=(active+1)+" / "+rows.length;next.disabled=active>=rows.length-1;}
controls.hidden=false;next.addEventListener("click",()=>{if(active<rows.length-1){active++;show();}});
reset.addEventListener("click",()=>{active=0;show();});show();
})();</script>""")


def _optional_evidence(data: Mapping[str, Any], title: str, identifier: str, rows_key: str) -> str:
    """Display only explicitly recorded temporal or incident evidence."""
    rows = "".join(f'<li><span>{_text(row["label"])}</span><strong>{_text(row["value"])}</strong></li>'
                   for row in data.get(rows_key, []))
    summary = f'<p>{_text(data["summary"])}</p>' if data.get("summary") else ""
    limits = f'<p class="note">{_text(data["limitations"])}</p>' if data.get("limitations") else ""
    return (f'<section class="workflow" id="{identifier}"><h2>{title}</h2>{summary}'
            f'<ul class="workflow-facts">{rows}</ul>{limits}</section>')



def render_workflow(report: Mapping[str, Any], *, compact: bool = False) -> str:
    out = []
    if report.get("ontology"):
        item = _ontology(report["ontology"])
        out.append(disclose(item, "What the data means (ontology)", "ontology-panel") if compact else item)
    if report.get("temporal_contract"):
        item = _optional_evidence(report["temporal_contract"], "When was the information available?",
                                  "temporal-contract", "fields")
        out.append(disclose(item, "Timing and available information", "temporal-panel") if compact else item)
    if report.get("incident_summary"):
        out.append(_optional_evidence(report["incident_summary"], "From repeated flags to review workload",
                                      "incident-summary", "metrics"))
    if report.get("bau"):
        item = _bau(report["bau"])
        out.append(disclose(item, "See recorded ongoing review", "bau-panel") if compact else item)
    return "".join(out)


WORKFLOW_CSS = """
.workflow h3{font-size:1.12rem;margin:18px 0 8px}.workflow h4{font-size:1rem;margin:10px 0 6px}
.workflow-facts,.workflow-derived{list-style:none;padding:0;margin:10px 0}
.workflow-facts li{display:flex;justify-content:space-between;gap:10px;padding:9px 0;border-bottom:1px solid #dbe5ea}
.workflow-facts strong{text-align:right;flex-shrink:0;max-width:45%;overflow-wrap:anywhere}
.workflow-mapping{border:1px solid #dce6ea;border-radius:10px;padding:12px;margin:9px 0}
.workflow-tag{display:inline-block;color:#345e68;background:#e7f1f1;padding:5px 8px;border-radius:6px;font-size:.82rem}
.workflow-derived li{padding:8px 0;border-bottom:1px solid #e4ebef;overflow-wrap:anywhere}
.workflow-control{display:flex;align-items:center;justify-content:space-between;gap:7px;margin:12px 0}
.workflow-control[hidden],.workflow-batch[hidden]{display:none}
.workflow-control button{border:1px solid #bdd5d6;background:#e6f3f2;color:#185d5a;border-radius:8px;padding:9px 12px;font:inherit;font-weight:650;cursor:pointer}
.workflow-control button:disabled{opacity:.5;cursor:default}
.workflow-control button[data-next]{background:#167d83;color:white}
.workflow-metrics{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin:10px 0}
.workflow-metrics div{background:#edf5f6;border-radius:8px;padding:10px}
.workflow-metrics span{font-size:.86rem;color:#475e72;display:block}
.workflow-metrics strong{display:block;font-size:1.5rem;color:#116b65}
.workflow-result{padding:12px;border-radius:8px;background:#e6f3f2}
"""
