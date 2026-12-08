"""Project the exact GDELT receipt into REFLEX's shared workflow display contract."""
from __future__ import annotations

from playbook import method_html


def ontology_display(ontology: dict, profile: dict) -> dict:
    field_labels = {
        "gkg_record_id": "GKG record ID", "source_collection_id": "Source collection",
        "source_common_name": "Publisher label", "themes": "News topics (themes)",
        "gkg_date_raw": "Release timestamp", "document_identifier": "Document identifier",
    }
    # Preserve the source interpretation receipt, including its staged state.
    mappings = [{
        "source": field_labels[row["field"]], "meaning": row["meaning"],
        "relationship": row["use"], "status": "Codebook/source mapping",
    } for row in ontology["selected_gkg_fields"]]
    for row in ontology.get("rejected_join_diagnostics", []):
        mappings.append({"source": row["candidate"], "meaning": (
            f"{row['exact_join_row_pairs']:,} candidate row pairs; "
            f"{row['left_overlap_rate']:.1%} and {row['right_overlap_rate']:.1%} overlap in the two sampled files."),
            "relationship":"Overlap is not an identity. Do not join these records.",
            "status":"Not approved"})
    return {
        **ontology,
        "source": ("GDELT is a record of what news sources reported. Its document-metadata file and its separate "
                   "coded Event file describe different things. We only use the document metadata for this rule. "
                   + ontology["status"] + "."),
        "facts": [
            {"label":"Complete release","value":profile["release_timestamp_utc"]},
            {"label":"Unique news metadata record IDs","value":f"{profile['unique_record_ids']:,}"},
            {"label":"Distinct publisher labels","value":f"{profile['publisher_count']:,}"},
            {"label":"Records with no theme tags","value":f"{profile['missing_legacy_themes']:,}"},
            {"label":"Economics-tagged records","value":f"{profile['economic_record_count']:,}"},
            {"label":"Approved joins between feeds","value":"0"},
        ],
        "mappings": mappings,
        "derived_features":[{"label":"Economics coverage share","unit":"percent",
            "recipe":"For one publisher and one release, count unique GKG records with at least one ECON_ tag, divide by all its GKG records, and multiply by 100. Missing tags count as untagged, not known absence."}],
        "limitations": ontology["invalid_join"]+" "+ontology["deployment"],
    }


def bau_display(replay: dict, observed: list[dict]) -> dict:
    """Playback actual poll receipts; derived cumulative totals must reconcile."""
    if (not replay["baseline_exact_payload_match"] or replay["topic_decisions"] != len(observed)
            or replay["topic_offset"] != len(observed)):
        raise ValueError("saved replay receipt does not reconcile to observations")
    batches = []
    cursor = reviews = abstained = 0
    arrivals = []
    for index, poll in enumerate(replay["polls"], 1):
        processed, duplicates = poll["processed"], poll["duplicates"]
        if poll["status"] != "ready" or poll["last_error"] or processed < 0 or duplicates < 0:
            raise ValueError("unexpected failure in saved real-input receipt")
        subset = observed[cursor:cursor+processed]
        if len(subset)!=processed:
            raise ValueError("poll receipt exceeds actual stored observations")
        flags = [item["payload"] for item in subset if item["payload"]["review"]]
        cursor += processed
        reviews += len(flags)
        abstained += sum(item["payload"]["abstained"] for item in subset)
        if processed:
            arrivals.append(processed)
        label = f"Release {len(arrivals)}" if processed else "Identical duplicate"
        note = (f"{processed} new complete publisher aggregates. "
                f"{abstained} of the {cursor} assessments so far lacked support; they are not negative results.")
        if index==1 and replay["partial_row_waited"]:
            note += " The next input line is incomplete and waits without a decision."
        if index==2 and replay["partial_row_waited"]:
            note += " The runtime reopened at the durable checkpoint; the completed line arrives now."
        if duplicates:
            if processed or duplicates != 1:
                raise ValueError("unexpected mixed duplicate receipt")
            note = "The identical previously processed event is delivered once more. The file cursor moves, but no new publisher assessment or review is created."
        batches.append({"label":label,"note":note,"source_records":processed+duplicates,
                        "real_activity_records":processed,"completed_cases":cursor,"open_cases":0,
                        "reviews":reviews,"cursor":f"line {poll['cursor_line']} · {poll['cursor_byte']:,} bytes",
                        "decision_cursor":cursor,"new_reviews":[{"label":p["publisher"],"reason":
                            f"{p['economic_records']} of {p['record_count']} records tagged economics ({p['economic_share']:.1%})."}
                            for p in flags]})
    pause = replay["synthetic_schema_control"]
    checkpoint = replay["source_checkpoint"]
    if (arrivals!=replay["released_batches"] or cursor!=len(observed)
            or checkpoint["processed_count"]!=cursor or checkpoint["duplicate_count"]!=1
            or checkpoint["line_number"]!=cursor+1
            or batches[-1]["cursor"]!=f"line {checkpoint['line_number']} · {checkpoint['byte_offset']:,} bytes"
            or pause["status"]!="pending_schema_review" or pause["processed"]!=0
            or pause["cursor_line"]!=checkpoint["line_number"] or pause["cursor_byte"]!=checkpoint["byte_offset"]):
        raise ValueError("saved source/checkpoint/control receipts do not reconcile")
    batches.append({"label":"Synthetic schema-control row",
        "note":f"A deliberately changed field was appended as a test, not a real publisher. REFLEX stops before line {pause['cursor_line']+1}; no assessment or review is added.",
        "source_records":1,"real_activity_records":0,"completed_cases":cursor,"open_cases":0,
        "reviews":reviews,"cursor":f"line {pause['cursor_line']} · {pause['cursor_byte']:,} bytes",
        "decision_cursor":cursor,"new_reviews":[]})
    return {
        "description": (f"One captured release was held back and fed through the actual local file reader, durable topic "
                        f"log and fixed-rule Reaction. Every publisher aggregate is complete before scoring (no open case). "
                        "These batches are receipt order, not new historical time periods."),
        "completed_label":"Publisher assessments (incl. abstentions)",
        "batches":batches,"batch_match":True,
        "runtime_model_calls":replay["runtime_llm_calls"],"external_actions":replay["external_actions"],
        "cursor_note": (f"Actual checkpoint: {checkpoint['line_number']} file lines including one duplicate, "
                        f"{replay['topic_offset']} durable topic decisions. Review counts and review cursor shown per batch are "
                        "cumulative from actual stored decisions. The synthetic schema pause remains pending."),
        "limitations": (f"Local replay took {replay['elapsed_seconds']:.2f} seconds in the recorded run. "
                        "No live feed, no genuine out-of-order release test, no production throughput claim. "
                        "Upstream manifest and catch-up are next steps, not implemented."),
    }


def add_method_section(review_html: str, report: dict) -> str:
    # The compact report exposes audit and method panels independently.
    # Keep the optional time-series plan out of the first screen.
    marker='<details class="section-disclosure" id="audit-panel">'
    if review_html.count(marker)!=1:
        raise ValueError("shared review renderer section contract changed")
    method=('<details class="section-disclosure"><summary>Why no more models yet?</summary>'
            +method_html(report)+'</details>')
    return review_html.replace(marker,method+marker,1)
