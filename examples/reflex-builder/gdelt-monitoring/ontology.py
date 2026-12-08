"""Read only the safe, source-bound portion of the prior staged ontology result."""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

# These source facts follow the GKG codebook and explicit normalizer. The
# prior semantic proposal, if supplied, is evidence only and is not promoted.
FIELDS = (
    {"field":"gkg_record_id","meaning":"Candidate document-metadata record identity",
     "use":"Deduplication and evidence; verified unique in this complete release."},
    {"field":"source_collection_id","meaning":"Source collection code; 1 is WEB",
     "use":"Reject non-WEB records in this bounded adapter."},
    {"field":"source_common_name","meaning":"Publisher/source label, not verified legal entity",
     "use":"Aggregate by source label within one release."},
    {"field":"themes","meaning":"Packed extracted or dictionary-based metadata tags",
     "use":"Count each record once if any tag has the exact ECON_ prefix; not factual claims."},
    {"field":"gkg_date_raw","meaning":"One release timestamp in this file",
     "use":"Nominal 15-minute batch identity; not verified publication/event time."},
    {"field":"document_identifier","meaning":"For WEB collection, a document URL",
     "use":"Count distinct identifiers for source quality only; do not retain URLs or infer joins."},
)


def source_ontology(profile: dict, summary: Path | None) -> dict:
    result = {"status":"codebook-based source mapping; prior discovery not supplied",
              "entities":[{"entity_id":"gkg","grain":"document metadata"},
                          {"entity_id":"events","grain":"coded event records"}],
              "selected_gkg_fields":list(FIELDS), "approved_relationships":[],
              "invalid_join":"Release timestamp is not a document key; coded Event rows and GKG documents have different grain.",
              "deployment":"This rule uses only GKG; prior ontology is not automatically approved or deployed."}
    if summary is None:
        return result
    raw = summary.read_bytes()
    data = json.loads(raw)
    sample, staged = data["sample"],data["luna_interpretation"]
    release = datetime.fromisoformat(profile["release_timestamp_utc"]).strftime("%Y%m%d%H%M%S")
    if (sample["preserved_raw_archives"]["gkg"]["sha256"] != profile["source_archive_sha256"]
            or sample["batch_timestamp_utc"]!=release
            or sample["full_batch_rows"]["gkg"]!=profile["row_count"]
            or staged["relationships"] or data["profile"]["accepted_relationship_hypotheses"]
            or staged["status"]!="awaiting_semantic_review"):
        raise ValueError("prior ontology evidence differs from this source or scope")
    entities={item["entity_id"]:item for item in staged["entities"]}
    if set(entities)!={"events","gkg"}:
        raise ValueError("prior ontology entity grain differs from this bounded example")
    safe_fields={"gkg_record_id","document_identifier","source_collection_id","source_common_name","themes"}
    field_evidence=[{key:item[key] for key in ("source_field","semantic_field","meaning","evidence")}
                    for item in entities["gkg"]["fields"] if item["source_field"] in safe_fields]
    if {item["source_field"] for item in field_evidence}!=safe_fields:
        raise ValueError("prior ontology does not support the selected source fields")
    diagnostics=[]
    for item in data["cross_feed_join_diagnostics_sample"]:
        diagnostics.append({key:item[key] for key in (
            "candidate","left_rows","right_rows","exact_join_row_pairs",
            "left_overlap_rate","right_overlap_rate","status")})
    result.update(status="prior Luna ontology staged; semantic human review pending",
                  prior_candidate_id=staged["candidate_id"], prior_ontology_sha256=staged["ontology_sha256"],
                  source_summary_sha256=sha256(raw).hexdigest(), source_profile_fingerprint=sample["source_profile_fingerprint"],
                  prior_profile_rows=sample["profiled_sample_rows"], prior_gkg_field_evidence=field_evidence,
                  rejected_join_diagnostics=diagnostics)
    return result
