"""Add visible source ontology and held-back BAU evidence to the shared review HTML."""
from __future__ import annotations

from html import escape


def _text(value) -> str:
    return escape(str(value),quote=True)


def _ontology_section(ontology: dict) -> str:
    fields="".join(f"<li><b>{_text(row['field'])}</b>: {_text(row['meaning'])}. "
                   f"{_text(row['use'])}</li>" for row in ontology["selected_gkg_fields"])
    joins="".join(
        f"<li>{_text(row['candidate'])}: "
        f"{row['exact_join_row_pairs']:,} candidate row pairs; "
        f"{row['left_overlap_rate']:.1%} left / {row['right_overlap_rate']:.1%} right overlap. "
        "Not an approved relationship.</li>"
        for row in ontology.get("rejected_join_diagnostics",[]))
    return (f'<section id="ontology-result"><h2>What the source means (ontology)</h2><p><b>{_text(ontology["status"])}.</b></p>'
            '<p>Two different grains: GKG document-level extracted metadata, and coded Event records. '
            'This review uses only GKG. <b>Zero approved joins.</b></p>'
            f'<p>{_text(ontology["invalid_join"])}</p><ul>{fields}</ul>'
            + (f'<h3>Prior join checks (1,000-row profiles)</h3><ul>{joins}</ul>' if joins else "")
            + f'<p class="caveat">{_text(ontology["deployment"])}</p></section>')


def _stream_section(replay: dict) -> str:
    # Poll results include the duplicate poll after the real releases.
    real_polls=[row for row in replay["polls"] if row["processed"]]
    batches="".join(
        f"<li>Release {i}: {row['processed']} new publisher records, "
        f"file cursor line {row['cursor_line']}, byte {row['cursor_byte']:,}."
        "</li>" for i,row in enumerate(real_polls,1))
    checkpoint=replay["source_checkpoint"]; control=replay["synthetic_schema_control"]
    return (
        '<section id="bau-replay"><h2>How the local intake ran</h2>'
        '<p><b>Held-back arrival demonstration, not a live feed.</b> All real records are from the same '
        'captured release. The file reader, durable topic log and registered Reaction were exercised.</p>'
        f'<p class="hero-number">{replay["topic_decisions"]:,}</p><p class="hero-label">'
        'Real aggregate decisions, exactly matching independent batch scoring.</p>'
        f'<ol>{batches}</ol><ul>'
        f'<li>{"Incomplete line waited for completion" if replay["partial_row_waited"] else "No partial line in this smaller source"}; runtime reopened after the first batch.</li>'
        f'<li>Identical duplicate suppressed: {checkpoint["duplicate_count"]}; file cursor {checkpoint["line_number"]}, '
        f'topic offset {replay["topic_offset"]}.</li>'
        f'<li><b>Synthetic schema-control row</b> paused before line {control["cursor_line"]+1}; '
        'no new real or synthetic decision published.</li>'
        f'<li>Zero runtime model calls; no external actions. Replay time {replay["elapsed_seconds"]:.2f} seconds '
        '(local demonstration, not a production throughput target).</li></ul>'
        '<p class="caveat">No genuine late event-time test is possible from one release. '
        'The schema pause is intentionally left pending; this is not an always-on deployment.</p></section>')


def add_dashboard_sections(review_html: str, ontology: dict, replay: dict) -> str:
    # Keep the shared human review intact. The local example adds only
    # visible application-specific evidence before the shared audit toggle.
    marker='<section><h2>Technical detail and evidence</h2>'
    if review_html.count(marker)!=1:
        raise ValueError("shared review renderer audit section contract changed")
    return review_html.replace(marker,_ontology_section(ontology)+_stream_section(replay)+marker,1)
