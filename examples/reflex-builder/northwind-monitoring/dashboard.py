"""Example-owned presentation of the recorded mapping and local BAU receipts.

This is a static, expandable replay record, not a streaming client. It renders
only existing source facts and runtime receipts without rerunning the lens.
"""
from html import escape


def text(value):
    return escape(str(value), quote=True)


def count(value):
    return f"{value:,}"


def entry(key, value):
    return f"<dt>{text(key)}</dt><dd>{text(value)}</dd>"


def _mapping(receipt, held, observations):
    relationships = "".join(
        f'<li class="nw-card"><b>{text(row["source"])}</b><span class="nw-edge">many → one</span>'
        f'<b>{text(row["target"])}</b><p>{count(row["matched_rows"])} / {count(row["source_rows"])} '
        f'matched references · {count(row["unique_target_keys"])} distinct target keys</p>'
        f'<details><summary>Declared SQL relationship</summary><code>{text(row["evidence"])}</code>'
        f'<p>{count(row["distinct_source_keys"])} distinct referenced keys.</p></details></li>'
        for row in receipt["relationships"])
    table_counts = "".join(f'<li><strong>{count(rows)}</strong>{text(name)}</li>'
                           for name, rows in receipt["table_rows"].items())
    # Show an actual flagged event where available; do not invent raw facts or
    # assume an example remains held back when the score cutoff changes.
    event, obs = max(zip(held, observations, strict=True), key=lambda pair: pair[1].value["score"])
    attrs, prov, score = event.attributes, event.provenance, obs.value
    days = score["features"]["days_to_ship"]
    inputs = (entry("OrderDate", attrs["order_date"])
              + entry("ShippedDate", event.event_time.date().isoformat())
              + entry("Order Detail rows", attrs["line_count"])
              + entry("ShipVia", attrs["shipper_id"]))
    lines = "".join(f"<li><code>{text(value)}</code></li>" for value in prov["order_line_keys"])
    hashes = "".join(entry(key, value) for key, value in receipt["source_sha256"].items())
    feature_details = (entry("Grain", receipt["mapping"]["grain"])
        + entry("Completion event", receipt["mapping"]["completion_time"])
        + entry("Elapsed days", receipt["mapping"]["days_to_ship"])
        + entry("Context: line count", receipt["mapping"]["line_count"])
        + entry("Context: shipper", receipt["mapping"]["shipper_id"])
        + entry("Integrity-only joins", receipt["mapping"]["other_joins"])
        + entry("Missing dates", receipt["mapping"]["missing_shipment"]))
    return (
        '<section class="nw-evidence" id="ontology"><p class="eyebrow">Build · actual source evidence</p>'
        '<h2>Ontology result: six tables, one completed order</h2>'
        '<p>This semantic map defines the identities, joins and meaning of a reviewable completion. '
        'It is an explicit application mapping validated against declared SQL foreign keys, '
        'not an LLM-inferred ontology or an operator-approved production mapping.</p>'
        f'<ul class="nw-counts">{table_counts}</ul><h3>Five verified relationships</h3>'
        '<p class="note">Read each arrow from referencing row to its unique parent. All references matched; '
        'many-to-one joins can multiply header facts unless details are grouped first.</p>'
        f'<ul class="nw-relations">{relationships}</ul><h3>Meaning and availability</h3>'
        f'<dl class="nw-facts">{feature_details}</dl>'
        '<p>Only after shipment is recorded can we use the elapsed interval. Line count and shipper '
        'are assumed available then, because the sample has no modification timestamps. '
        'Calendar dates have day precision only.</p>'
        f'<div class="nw-card"><h3>{text(obs.subject)}: raw record → features</h3>'
        f'<dl class="nw-facts">{inputs}</dl>'
        f'<div class="formula">{text(event.event_time.date().isoformat())} − '
        f'{text(attrs["order_date"])} = <strong>{days:g} calendar days</strong></div>'
        f'<p>Historical reference: <b>{score["expected_days"]:g} days</b>; excess score '
        f'<b>{score["score"]:g}</b>; cutoff <b>{score["threshold"]:g}</b>. '
        f'{"Review requested" if score["is_anomaly"] else "No review"}.</p>'
        '<p>Shipper and line count are tested as grouping context; '
        'neither contributes directly to the elapsed-day score.</p>'
        '<details><summary>Exact source row lineage</summary>'
        f'<dl class="nw-facts">{entry("Order header", prov["order_header"])}'
        f'{entry("Shipment date", prov["shipment_date"])}{entry("Shipper", prov["shipper"])}'
        f'{entry("Normalized event", event.event_id)}{entry("Observation", obs.observation_id)}</dl>'
        f'<p>Distinct detail line keys:</p><ul class="nw-keys">{lines}</ul></details></div>'
        f'<p><strong>{count(receipt["completed_orders"])}</strong> completed orders are eligible; '
        f'<strong>{count(receipt["unavailable_shipment_date_count"])}</strong> missing shipment dates abstain.</p>'
        '<details><summary>Verified source fingerprints</summary>'
        f'<dl class="nw-facts">{entry("Complete source fingerprint", receipt["source_fingerprint"])}'
        f'{hashes}</dl></details></section>'
    )


def _replay(summary, events):
    if summary is None:
        return ('<section class="nw-evidence" id="bau"><h2>Ongoing BAU replay</h2>'
                '<p>Not run in this build. No recorded runtime evidence is available.</p></section>')
    by_id = {event.event_id: event for event in events}
    stage_copy = {
        "first_batch": ("Release 1 · partial row waits", "A complete line is required before consumption; the incomplete tail waits."),
        "restart_and_second_batch": ("Release 2 · reopen and resume", "Close and recreate the source/listener/runtime handles, append the missing newline, and release a late completion plus an identical duplicate."),
        "final_batch": ("Release 3 · remaining held-back orders", "Consume the remaining records without changing the approved package."),
        "synthetic_schema_probe": ("Schema-change probe · stop before scoring", "Append a separate synthetic incompatible row to demonstrate the guard. This is not a historical order."),
    }
    panels = []
    for row in summary["checkpoint_timeline"]:
        title, description = stage_copy[row["stage"]]
        facts = (
            entry("Complete appended rows", count(row["released_complete_rows"]))
            + entry("New unique observations", count(row["new_unique_scored"]))
            + entry("Cumulative unique observations", count(row["cumulative_unique_scored"]))
            + entry("New reviews", count(len(row["new_review_event_ids"])))
            + entry("Cumulative reviews", count(row["cumulative_reviews"]))
            + entry("Cursor line", count(row["cursor_line"]))
            + entry("Cursor byte", count(row["cursor_byte"]))
            + entry("Duplicate suppressed", count(row["duplicates"]))
            + entry("Late events accepted", count(row["late_arrivals"]))
            + entry("Incomplete bytes waiting", count(row["incomplete_tail_bytes"]))
            + entry("Topic offset", count(row["topic_offsets"][0]["sequence"]))
            + entry("Status", row["status"].replace("_", " ")))
        review_ids = row["new_review_event_ids"]
        labels = ", ".join(by_id[event_id].entity_ids[0] for event_id in review_ids) or "None"
        pause = f'<p class="warning">{text(row["pending_review"])}</p>' if row["pending_review"] else ""
        panels.append(
            '<li class="nw-card"><details>'
            f'<summary><strong>{text(title)}</strong><span>{count(row["new_unique_scored"])} '
            f'new observations · {count(len(review_ids))} new reviews</span></summary>'
            f'<p>{text(description)}</p><dl class="nw-facts">{facts}</dl>'
            f'<p><b>New review queue:</b> {text(labels)}</p>{pause}</details></li>')
    status = summary["source_checkpoint"]
    final_offset = summary["topic_offsets"][0]
    cursor = f"{count(status['line_number'])} lines / {count(status['byte_offset'])} bytes"
    return (
        '<section class="nw-evidence" id="bau"><p class="eyebrow">Serve · recorded local replay</p>'
        '<h2>Ongoing BAU: what happens as data arrive</h2>'
        '<p>This is the record of an actual bounded local replay of held-back historical completions, '
        'not a live Northwind feed. Select each release below to examine its measured receipt. '
        'No network connection or model call is made by this page.</p>'
        f'<ul class="nw-counts"><li><strong>{count(summary["runtime_observations"])}</strong>Unique observations</li>'
        f'<li><strong>{count(summary["review_flags"])}</strong>Review requests</li>'
        f'<li><strong>{count(summary["runtime_llm_calls"])}</strong>Runtime model calls</li></ul>'
        '<p class="nw-flow">Append-only JSONL → durable cursor → topic listener → approved Reaction → review queue</p>'
        f'<ol class="nw-timeline">{"".join(panels)}</ol>'
        '<h3>Recovery and source integrity checks</h3>'
        f'<dl class="nw-facts">{entry("Partial order held across restart", by_id[summary["partial_event_id"]].entity_ids[0])}'
        f'{entry("Identical duplicate suppressed", by_id[summary["duplicate_event_id"]].entity_ids[0])}'
        f'{entry("Deliberately late completion accepted", by_id[summary["late_event_id"]].entity_ids[0])}'
        f'{entry("Final durable cursor", cursor)}'
        f'{entry("Final topic offset", final_offset["sequence"])}{entry("Quarantined", final_offset["quarantined"])}'
        f'{entry("Full scores and lineage equal frozen batch", "Verified" if summary["full_scores_and_lineage_match"] else "Not verified")}'
        f'{entry("Synthetic incompatible row unscored", "Verified" if summary["synthetic_breaking_schema_unscored"] else "Not verified")}</dl>'
        '<p>The local harness approves this exact package only for the recorded demonstration. '
        'A real operator must approve the source and version, set a poll cadence and retention policy, '
        'watch freshness, review failures and decide whether a new schema or lens should be approved. '
        'No external action or fabricated human verdict follows from any flag.</p></section>'
    )


# Scoped styles: reuse the shared report layout without changing its renderer.
STYLE = """
.nw-evidence {overflow-wrap:anywhere}
.nw-evidence h3 {margin:18px 0 8px}
.nw-counts {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));list-style:none;padding:0;gap:8px}
.nw-counts li {padding:9px;background:#eef5f6;border-radius:9px;font-size:.86rem;min-width:0}
.nw-counts strong {display:block;color:#116b65;font-size:1.3rem}
.nw-relations,.nw-timeline,.nw-keys {padding:0;list-style:none}
.nw-card {background:#f6fafb;border:1px solid #dbe6eb;border-radius:10px;padding:12px;margin:10px 0}
.nw-edge {display:block;color:#116b65;font-size:.85rem;font-weight:700;margin:4px 0}
.nw-card p {font-size:.89rem}
.nw-facts {display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.3fr);gap:6px 12px;margin:8px 0 16px}
.nw-facts dt {font-weight:650;color:#35566a;font-size:.86rem}
.nw-facts dd {margin:0;font-size:.89rem}
.nw-timeline details summary strong,.nw-timeline details summary span {display:block}
.nw-timeline details summary span {font-size:.83rem;font-weight:400;margin:4px 0}
.nw-flow {background:#e9f3f3;padding:12px;border-radius:9px;font-weight:600}
.nw-evidence code {font-size:.75rem;overflow-wrap:anywhere}
.nw-links a {color:#116b65;font-weight:650}
@media(min-width:640px){.nw-counts {grid-template-columns:repeat(3,minmax(0,1fr))}}
"""


def add_evidence_sections(html, report, held, observations, *, stream_summary):
    """Insert navigation and recorded source/BAU evidence before the method."""
    marker = '<section class="technical" id="method">'
    if html.count(marker) != 1 or html.count("</style>") != 1 or html.count("</header>") != 1:
        raise ValueError("unexpected shared review dashboard layout")
    anchors = ('<p class="nw-links"><a href="#ontology">See the actual ontology ↓</a> · '
               '<a href="#bau">Inspect BAU replay ↓</a></p>')
    return (html.replace("</style>", STYLE + "</style>", 1)
        .replace("</header>", anchors + "</header>", 1)
        .replace(marker, _mapping(report["source_mapping_receipt"], held, observations)
                 + _replay(stream_summary, held) + marker, 1))
