"""Example-owned presentation of the recorded mapping and local BAU receipts.

This is a static, expandable replay record, not a streaming client. It renders
only existing source facts and runtime receipts without rerunning the lens.
"""
from html import escape
from reflex.review_cards import disclose
from reflex.review_workflow import _bau


def text(value):
    return escape(str(value), quote=True)


def count(value):
    return f"{value:,}"


def entry(key, value):
    return f"<dt>{text(key)}</dt><dd>{text(value)}</dd>"


def _review_queue(held, observations):
    rows = []
    for event, obs in sorted(zip(held, observations, strict=True),
                             key=lambda pair: -pair[1].value["score"]):
        value = obs.value
        if not value["is_anomaly"]:
            continue
        elapsed = value["features"]["days_to_ship"]
        rows.append(
            f'<li class="nw-card"><h3>{text(obs.subject)}</h3>'
            f'<p>{text(event.attributes["order_date"])} to {text(event.event_time.date().isoformat())}</p>'
            f'<div class="comparison"><div><span>Days to ship</span><strong>{elapsed:g} days</strong></div>'
            f'<div><span>Usual time</span><strong>{value["expected_days"]:g} days</strong></div></div>'
            f'<p><b>{value["score"]:g} extra days</b> &gt; {value["threshold"]:g}-day review cutoff.</p>'
            f'<p>{event.attributes["line_count"]} order lines · recorded shipper {event.attributes["shipper_id"]}</p>'
            '<p>Check the dates, recorded shipping history, and any reason for the delay. '
            'The data cannot tell us why it took longer.</p></li>')
    return (
        '<section id="review-queue" class="nw-evidence"><p class="eyebrow">Results · what to check</p>'
        '<h2>Orders to investigate</h2>'
        f'<p>{len(rows)} completed orders cross the review cutoff. '
        'This is a queue of possible problems, not a list of proven mistakes.</p>'
        f'<ul class="nw-keys">{"".join(rows) if rows else "<li>No orders crossed the cutoff.</li>"}</ul>'
        '<p>Record whether each review was useful, not useful, or needs more context. '
        'Do not penalise a carrier or alter a process on the score alone.</p></section>')


def _candidate_choices(audit):
    cards = []
    for row in audit["results"]:
        name = row["name"]
        trial = ("Original candidate" if row["participated_in_frozen_selection"] else
                 "Extra diagnostic only")
        group_sizes = ", ".join(f"{label}: {n}" for label, n in row["fit_group_sizes"].items())
        median_error = f"{row['median_absolute_error_days']:.1f} days"
        mean_error = f"{row['mean_absolute_error_days']:.2f} days"
        cards.append(
            f'<li class="nw-card"><p class="eyebrow">{trial}</p><b>{text(name)}</b>'
            f'<p>{text(row["rationale"])}</p>'
            f'<dl class="nw-facts">{entry("Typical error (median)", median_error)}'
            f'{entry("Average error (mean)", mean_error)}'
            f'{entry("Groups with enough earlier orders", row["supported_group_count"])}'
            f'{entry("Later orders needing all-order fallback", row["selection_fallback_count"])}</dl>'
            f'<details><summary>Earlier orders per group</summary><p>{text(group_sizes)}</p></details></li>')
    pooled = audit["results"][0]
    peer = audit["results"][1]
    if pooled["median_absolute_error_days"] == peer["median_absolute_error_days"]:
        comparison = "The original all-order and shipper/size comparisons tied. Keep the simpler median."
    elif pooled["median_absolute_error_days"] < peer["median_absolute_error_days"]:
        comparison = "The original all-order comparison made smaller typical errors."
    else:
        comparison = "The original shipper/size comparison made smaller typical errors."
    others = audit["results"][2:]
    if all(row["median_absolute_error_days"] >= pooled["median_absolute_error_days"]
           and row["mean_absolute_error_days"] >= pooled["mean_absolute_error_days"] for row in others):
        extra = "None of the four extra alternatives improved the typical or average error against the all-order median."
    else:
        extra = "Some extra diagnostics differed; assess any improvement in a separately proposed version."
    return (
        '<section id="candidate-choices" class="nw-evidence"><p class="eyebrow">Build · choose the simplest good comparison</p>'
        '<h2>How did we decide what counts as usual?</h2>'
        f'<p>Learn from {count(audit["fit_rows"])} earlier completed orders. '
        f'Compare typical shipping-time estimates on {count(audit["selection_rows"])} later training orders '
        'before using the separate review-cutoff and held-back periods.</p>'
        '<p>Each comparison guesses the usual number of shipping days from earlier orders. '
        'The absolute error is how many days away that guess was from the observed duration. '
        'The middle error (median) limits the influence of unusually long cases. '
        'The average error is a secondary check; lower is better for estimating usual duration.</p>'
        f'<p>Groups need at least {audit["minimum_fit_group_rows"]} earlier orders; smaller groups fall back '
        'to the all-order median. No later cases are used to estimate that median.</p>'
        f'<p><b>Decision:</b> {text(comparison)} {text(extra)} '
        'The extra alternatives below did not enter the original selection '
        'and do not change the approved demonstration package.</p>'
        f'<ul class="nw-keys">{"".join(cards)}</ul>'
        '<h3>Why not clustering or a Gaussian mixture model?</h3>'
        '<p>Grouping orders into clusters (including a Gaussian mixture) might help if orders belonged to distinct processes. '
        'Here, grouping the very shipment time we want to assess can treat a cluster of long delays as ordinary. '
        'The recorded shipper numbers are IDs, not measurements. '
        'More elaborate groups would need enough repeat examples and evidence that they improve the review. '
        'So the simple, explainable business comparisons are the useful first step.</p>'
        f'<p class="note">{text(audit["seasonality_limit"])} {text(audit["evaluation_limit"])} '
        'A 5% review budget is a separate decision about workload, not an estimate of the number of mistakes.</p></section>')


def _mapping(receipt, held, observations):
    relationships = "".join(
        f'<li class="nw-card"><div class="semantic-edge"><div><small>Many records</small><b>{text(row["source"])}</b></div>'
        f'<span class="semantic-arrow" aria-hidden="true">↓</span>'
        f'<div><small>One referenced record</small><b>{text(row["target"])}</b></div></div><p>{count(row["matched_rows"])} / {count(row["source_rows"])} '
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
        '<h2>What the data means (ontology)</h2>'
        '<p>These six tables describe orders, their detail lines, customers, products, suppliers and shippers. The map explains how they connect to a completed shipment. '
        'The connections were checked against the database’s declared keys. This is a code-defined mapping, '
        'not an LLM-inferred ontology or an operator-approved production mapping.</p>'
        f'<ul class="nw-counts">{table_counts}</ul><h3>Five verified links between tables</h3>'
        '<p class="note">Follow each arrow from a record to the record it refers to. All references matched; '
        'several product lines may belong to one order. Count the lines first so the order is counted only once.</p>'
        f'<ul class="nw-relations">{relationships}</ul><h3>What we can know when an order ships</h3>'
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
        "first_batch": ("Release 1 · partial row waits", "The last record was only partly written. REFLEX waits rather than scoring an incomplete order."),
        "restart_and_second_batch": ("Release 2 · reopen and resume", "The listener restarts and resumes from its saved place. Complete the unfinished record, release one earlier shipment late, and replay one identical record."),
        "final_batch": ("Release 3 · remaining held-back orders", "Consume the remaining records without changing the approved package."),
        "synthetic_schema_probe": ("Schema-change probe · stop before scoring", "Send a deliberately changed-format test record. REFLEX stops before scoring it. This is not a historical order."),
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
            + entry("Saved file position (line)", count(row["cursor_line"]))
            + entry("Saved file position (bytes)", count(row["cursor_byte"]))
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
        '<h2>Ongoing review (BAU): what happens as shipments arrive</h2>'
        '<p>This is the record of an actual bounded local replay of held-back historical completions, '
        'not a live Northwind feed. Select each release below to examine its measured receipt. '
        'No network connection or model call is made by this page.</p>'
        f'<ul class="nw-counts"><li><strong>{count(summary["runtime_observations"])}</strong>Unique observations</li>'
        f'<li><strong>{count(summary["review_flags"])}</strong>Review requests</li>'
        f'<li><strong>{count(summary["runtime_llm_calls"])}</strong>Runtime model calls</li></ul>'
        '<p class="nw-flow">New records → saved file position → event listener → approved rule → review queue</p>'
        f'<ol class="nw-timeline">{"".join(panels)}</ol>'
        '<h3>Recovery and source integrity checks</h3>'
        f'<dl class="nw-facts">{entry("Partial order held across restart", by_id[summary["partial_event_id"]].entity_ids[0])}'
        f'{entry("Identical duplicate suppressed", by_id[summary["duplicate_event_id"]].entity_ids[0])}'
        f'{entry("Deliberately late completion accepted", by_id[summary["late_event_id"]].entity_ids[0])}'
        f'{entry("Final durable cursor", cursor)}'
        f'{entry("Final topic offset", final_offset["sequence"])}{entry("Quarantined", final_offset["quarantined"])}'
        f'{entry("Full scores and lineage equal frozen batch", "Verified" if summary["full_scores_and_lineage_match"] else "Not verified")}'
        f'{entry("Synthetic incompatible row unscored", "Verified" if summary["synthetic_breaking_schema_unscored"] else "Not verified")}</dl>'
        '<p>The demonstration uses a scripted approval of the saved rule, not a real operator approval. '
        'A real operator must approve the source and rule, decide how often to check for new records and how long to keep them, '
        'watch for stale or failed data and decide whether a changed data format or scoring rule needs review. '
        'No external action or fabricated human verdict follows from any flag.</p></section>'
    )


def _replay_stepper(summary, events):
    if summary is None:
        return _replay(summary, events)
    by_id = {event.event_id: event for event in events}
    notes = {
        "first_batch": ("Release 1", "The next partially written record waits."),
        "restart_and_second_batch": ("Restart + release 2", "Reopen at the durable checkpoint; finish the partial record, deliver one earlier shipment late and repeat one identical record."),
        "final_batch": ("Release 3", "Consume remaining archived completed orders."),
        "synthetic_schema_probe": ("Synthetic schema check", "One deliberately incompatible test row, not a real order. No observation was added."),
    }
    batches = []
    for row in summary["checkpoint_timeline"]:
        label, note = notes[row["stage"]]
        batches.append({"label":label,"note":note,
            "source_records":row["released_complete_rows"], "completed_cases":row["cumulative_unique_scored"],
            "reviews":row["cumulative_reviews"], "cursor":f'line {row["cursor_line"]} · {row["cursor_byte"]:,} bytes',
            "decision_cursor":row["topic_offsets"][0]["sequence"],
            "new_reviews":[{"label":by_id[key].entity_ids[0],"reason":"Completed shipment exceeded the frozen elapsed-days cutoff."}
                           for key in row["new_review_event_ids"]]})
    view = {"description":"Actual local replay of archived completed orders through the file reader, persisted topic and frozen rule.",
            "observation_grain":"order", "completed_label":"Unique orders assessed", "batches":batches,
            "batch_match":summary["full_scores_and_lineage_match"], "runtime_model_calls":summary["runtime_llm_calls"],
            "external_actions":summary["external_actions"],
            "limitations":"The duplicate, intentionally late record, partial write and incompatible schema are controlled integrity checks. The delivery batches are replay order, not live shipments. No human verdicts were fabricated."}
    return _bau(view) + disclose(_replay(summary, events).replace('id="bau"','id="bau-details"',1),
                                "Exact restart, duplicate, late and schema receipts", "nw-bau-receipts")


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
    anchors = ('<p class="nw-links"><a href="#review-queue">Orders to review ↓</a> · '
               '<a href="#ontology">What the data means ↓</a> · '
               '<a href="#candidate-choices">Compare methods ↓</a> · '
               '<a href="#bau">See ongoing review ↓</a></p>')
    panel_marker = '<details class="section-disclosure" id="method-panel">'
    insertion = panel_marker if panel_marker in html else marker
    return (html.replace("</style>", STYLE + "</style>", 1)
        .replace("</header>", "</header>" + anchors + disclose(_review_queue(held, observations), "All orders to investigate", "review-queue-panel"), 1)
        .replace(insertion,
                 disclose(_mapping(report["source_mapping_receipt"], held, observations),
                          "What the data means (ontology)", "ontology-panel")
                 + disclose(_candidate_choices(report["candidate_audit"]),
                            "Compare six approaches", "candidate-panel")
                 + disclose(_replay_stepper(stream_summary, held), "See recorded ongoing review", "bau-panel")
                 + insertion, 1))
