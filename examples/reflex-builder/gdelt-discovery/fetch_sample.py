"""Fetch and normalize one reproducible public GDELT 2.0 batch for REFLEX.

Raw GDELT archives are preserved unchanged. The normalized TSVs add readable
column headers using the official codebook order and ISO timestamps while
retaining the original timestamp fields. Only the first N rows are normalized;
aggregate category and source counts are calculated over the entire batch.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import urllib.request
import zipfile
from urllib.parse import urlparse

from reflex.ontology_sources import profile_sources


EVENT_FIELDS = """GlobalEventID SQLDATE MonthYear Year FractionDate Actor1Code Actor1Name Actor1CountryCode Actor1KnownGroupCode Actor1EthnicCode Actor1Religion1Code Actor1Religion2Code Actor1Type1Code Actor1Type2Code Actor1Type3Code Actor2Code Actor2Name Actor2CountryCode Actor2KnownGroupCode Actor2EthnicCode Actor2Religion1Code Actor2Religion2Code Actor2Type1Code Actor2Type2Code Actor2Type3Code IsRootEvent EventCode EventBaseCode EventRootCode QuadClass GoldsteinScale NumMentions NumSources NumArticles AvgTone Actor1Geo_Type Actor1Geo_FullName Actor1Geo_CountryCode Actor1Geo_ADM1Code Actor1Geo_ADM2Code Actor1Geo_Lat Actor1Geo_Long Actor1Geo_FeatureID Actor2Geo_Type Actor2Geo_FullName Actor2Geo_CountryCode Actor2Geo_ADM1Code Actor2Geo_ADM2Code Actor2Geo_Lat Actor2Geo_Long Actor2Geo_FeatureID ActionGeo_Type ActionGeo_FullName ActionGeo_CountryCode ActionGeo_ADM1Code ActionGeo_ADM2Code ActionGeo_Lat ActionGeo_Long ActionGeo_FeatureID DATEADDED SOURCEURL""".split()
GKG_FIELDS = ["GKGRECORDID", "V2.1DATE", "V2SOURCECOLLECTIONIDENTIFIER", "V2SOURCECOMMONNAME",
    "V2DOCUMENTIDENTIFIER", "V1COUNTS", "V2.1COUNTS", "V1THEMES", "V2ENHANCEDTHEMES",
    "V1LOCATIONS", "V2ENHANCEDLOCATIONS", "V1PERSONS", "V2ENHANCEDPERSONS",
    "V1ORGANIZATIONS", "V2ENHANCEDORGANIZATIONS", "V1.5TONE", "V2.1ENHANCEDDATES",
    "V2GCAM", "V2.1SHARINGIMAGE", "V2.1RELATEDIMAGES", "V2.1SOCIALIMAGEEMBEDS",
    "V2.1SOCIALVIDEOEMBEDS", "V2.1QUOTATIONS", "V2.1ALLNAMES", "V2.1AMOUNTS",
    "V2.1TRANSLATIONINFO", "V2EXTRASXML"]
EVENT_NORMALIZED = [name.casefold() for name in EVENT_FIELDS]
GKG_NORMALIZED = ["gkg_record_id", "gkg_date_raw", "source_collection_id", "source_common_name",
    "document_identifier", "counts_legacy", "counts", "themes", "enhanced_themes",
    "locations", "enhanced_locations", "persons", "enhanced_persons", "organizations",
    "enhanced_organizations", "tone", "enhanced_dates", "gcam_measures", "sharing_image_url",
    "related_image_urls", "social_image_embed_urls", "social_video_embed_urls", "quotations",
    "all_names", "amounts", "translation_info", "extras_xml"]
QUAD_LABELS = {"1": "Verbal Cooperation", "2": "Material Cooperation",
               "3": "Verbal Conflict", "4": "Material Conflict"}
GKG_LOOKUP_URL = "https://data.gdeltproject.org/documentation/GDELT-Global_Knowledge_Graph_Codebook-V2.1.pdf"
EVENT_LOOKUP_URL = "https://data.gdeltproject.org/documentation/GDELT-Event_Codebook-V2.0.pdf"
CAMEO_URL = "https://gdeltproject.org/data/lookups/CAMEO.eventcodes.txt"


def _download(url: str, target: Path, *, max_bytes: int = 100_000_000) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "REFLEX-GDELT-discovery/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"download exceeded safety bound: {url}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return {"url": url, "file": target.name, "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(), "md5": hashlib.md5(data).hexdigest()}


def _iso_utc(value: str, fmt: str) -> str:
    if not value:
        return ""
    return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc).isoformat()


def _process_zip(path: Path, source_fields: list[str], normalized_fields: list[str], output_fields: list[str], *, sample_limit: int, out_path: Path,
                 is_gkg: bool = False, event_roots: Counter | None = None,
                 quad_classes: Counter | None = None, sources: Counter | None = None,
                 themes: Counter | None = None, source_collections: Counter | None = None) -> int:
    with zipfile.ZipFile(path) as archive:
        members = [name for name in archive.namelist() if name.casefold().endswith(".csv")]
        if len(members) != 1:
            raise ValueError(f"expected one CSV member in {path.name}, found {len(members)}")
        with archive.open(members[0]) as raw, io.TextIOWrapper(raw, encoding="utf-8", errors="replace") as text:
            reader = csv.reader(text, delimiter="\t")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with out_path.open("w", encoding="utf-8", newline="") as output:
                writer = csv.DictWriter(output, fieldnames=output_fields, delimiter="\t", lineterminator="\n")
                writer.writeheader()
                row_count = 0
                for values in reader:
                    row_count += 1
                    if len(values) != len(source_fields):
                        raise ValueError(f"{path.name} row {row_count} has {len(values)} fields, expected {len(source_fields)}")
                    raw_row = dict(zip(source_fields, values, strict=True))
                    row = dict(zip(normalized_fields, values, strict=True))
                    if is_gkg:
                        if raw_row["V2.1DATE"]:
                            row["gkg_published_at_utc"] = _iso_utc(raw_row["V2.1DATE"], "%Y%m%d%H%M%S")
                        # The public record identifier begins with the 15-minute processing slot.
                        record_stamp = raw_row["GKGRECORDID"].split("-", 1)[0]
                        row["record_batch_time_utc"] = _iso_utc(record_stamp, "%Y%m%d%H%M%S")
                        if sources is not None and row["source_common_name"]:
                            sources[row["source_common_name"]] += 1
                        if source_collections is not None and row["source_collection_id"]:
                            source_collections[row["source_collection_id"]] += 1
                        if themes is not None:
                            themes.update(value for value in row["themes"].split(";") if value)
                    else:
                        row["event_day_utc"] = _iso_utc(raw_row["SQLDATE"], "%Y%m%d") if raw_row["SQLDATE"] else ""
                        row["dateadded_utc"] = _iso_utc(raw_row["DATEADDED"], "%Y%m%d%H%M%S") if raw_row["DATEADDED"] else ""
                        if event_roots is not None and row["eventrootcode"]:
                            event_roots[row["eventrootcode"]] += 1
                        if quad_classes is not None and row["quadclass"]:
                            quad_classes[row["quadclass"]] += 1
                    if row_count <= sample_limit:
                        writer.writerow(row)
    return row_count


def _cross_feed_overlap(events_file: Path, gkg_file: Path) -> list[dict]:
    """Measure obvious, tempting cross-feed joins without approving any of them."""
    with events_file.open(encoding="utf-8", newline="") as stream:
        events = list(csv.DictReader(stream, delimiter="\t"))
    with gkg_file.open(encoding="utf-8", newline="") as stream:
        gkg = list(csv.DictReader(stream, delimiter="\t"))

    def report(label: str, left: list[str], right: list[str], caution: str) -> dict:
        left_present = [value for value in left if value]
        right_present = [value for value in right if value]
        left_set, right_set = set(left_present), set(right_present)
        overlap = left_set & right_set
        left_counts, right_counts = Counter(left_present), Counter(right_present)
        row_pairs = sum(left_counts[key] * right_counts[key] for key in overlap)
        return {"candidate": label, "left_rows": len(events), "right_rows": len(gkg),
            "left_distinct": len(left_set), "right_distinct": len(right_set),
            "distinct_overlap": len(overlap),
            "left_overlap_rate": round(len(overlap) / len(left_set), 6) if left_set else 0.0,
            "right_overlap_rate": round(len(overlap) / len(right_set), 6) if right_set else 0.0,
            "left_value_uniqueness": round(len(left_set) / len(left_present), 6) if left_present else 0.0,
            "right_value_uniqueness": round(len(right_set) / len(right_present), 6) if right_present else 0.0,
            "exact_join_row_pairs": row_pairs, "status": "diagnostic only; not approved",
            "interpretation": caution}

    event_urls = [row["sourceurl"].strip() for row in events]
    gkg_docs = [row["document_identifier"].strip() for row in gkg]
    left_domains = [(urlparse(value).hostname or "").casefold() for value in event_urls]
    right_domains = [value.strip().casefold() for value in (row["source_common_name"] for row in gkg)]
    return [
        report("Events DATEADDED vs GKG record-batch timestamp",
            [row["dateadded_utc"] for row in events], [row["record_batch_time_utc"] for row in gkg],
            "False key: this is the shared 15-minute processing batch time, not a document or event identifier."),
        report("Events SOURCEURL vs GKG document identifier", event_urls, gkg_docs,
            "Plausible partial document link, but coverage is measured only on this sample and falls below the 80% source-value acceptance floor; do not stage a join."),
        report("Events SOURCEURL hostname vs GKG source common name", left_domains, right_domains,
            "Publisher-level coincidence only: many documents share a hostname, so it cannot identify the same news item."),
    ]


def fetch_sample(timestamp: str, output: str | Path, *, sample_limit: int = 1000) -> dict:
    if not (len(timestamp) == 14 and timestamp.isdigit()):
        raise ValueError("timestamp must use YYYYMMDDHHMMSS")
    if not 1 <= sample_limit <= 10_000:
        raise ValueError("sample-limit must be between 1 and 10000")
    root = Path(output).expanduser().resolve()
    raw_dir, normalized_dir = root / "raw", root / "normalized"
    base = f"https://data.gdeltproject.org/gdeltv2/{timestamp}"
    event_url, gkg_url = f"{base}.export.CSV.zip", f"{base}.gkg.csv.zip"
    event_zip, gkg_zip = raw_dir / "events.zip", raw_dir / "gkg.zip"
    event_raw = _download(event_url, event_zip)
    gkg_raw = _download(gkg_url, gkg_zip)
    cameo_raw = _download(CAMEO_URL, raw_dir / "CAMEO.eventcodes.txt", max_bytes=2_000_000)
    cameo_text = (raw_dir / cameo_raw["file"]).read_text(encoding="utf-8")
    cameo = {row["CAMEOEVENTCODE"]: row["EVENTDESCRIPTION"] for row in
        csv.DictReader(io.StringIO(cameo_text), delimiter="\t")}
    event_roots, quad_classes, sources, themes, source_collections = Counter(), Counter(), Counter(), Counter(), Counter()
    events_file, gkg_file = normalized_dir / "events.tsv", normalized_dir / "gkg.tsv"
    event_rows = _process_zip(event_zip, EVENT_FIELDS, EVENT_NORMALIZED,
        EVENT_NORMALIZED + ["event_day_utc", "dateadded_utc"],
        sample_limit=sample_limit, out_path=events_file, event_roots=event_roots, quad_classes=quad_classes)
    gkg_rows = _process_zip(gkg_zip, GKG_FIELDS, GKG_NORMALIZED,
        GKG_NORMALIZED + ["gkg_published_at_utc", "record_batch_time_utc"],
        sample_limit=sample_limit, out_path=gkg_file, is_gkg=True, sources=sources, themes=themes,
        source_collections=source_collections)
    bundle = profile_sources([events_file, gkg_file], sample_limit=sample_limit)
    profile = bundle.catalog.model_dump(mode="json")
    (root / "source-profile.json").write_text(json.dumps(profile, indent=2, sort_keys=True) + "\n")
    event_category_counts = [{"event_root_code": code, "description": cameo.get(code, "Unmapped code"), "count": count}
        for code, count in event_roots.most_common()]
    aggregate = {"source_timestamp_utc": datetime.strptime(timestamp, "%Y%m%d%H%M%S").replace(
            tzinfo=timezone.utc).isoformat(),
        "event_rows_full_batch": event_rows, "gkg_rows_full_batch": gkg_rows,
        "event_root_code_counts_full_batch": event_category_counts,
        "quad_class_counts_full_batch": [{"quad_class": code, "label": QUAD_LABELS.get(code, "unknown"), "count": count}
            for code, count in quad_classes.most_common()],
        "top_10_gkg_source_names_full_batch": [{"source_common_name": name, "count": count}
            for name, count in sources.most_common(10)],
        "gkg_source_collection_id_counts_full_batch": [{"source_collection_id": code, "count": count}
            for code, count in source_collections.most_common()],
        "top_20_gkg_theme_codes_full_batch": [{"theme_code": theme, "count": count}
            for theme, count in themes.most_common(20)],
        "cross_feed_join_diagnostics_sample": _cross_feed_overlap(events_file, gkg_file)}
    (root / "aggregate-categories.json").write_text(json.dumps(aggregate, indent=2, sort_keys=True) + "\n")
    top_roots = "; ".join(f"{item['event_root_code']} {item['description']}={item['count']}"
        for item in event_category_counts)
    quads = "; ".join(f"{item['label']}={item['count']}" for item in aggregate["quad_class_counts_full_batch"])
    top_themes = "; ".join(f"{item['theme_code']}={item['count']}"
        for item in aggregate["top_20_gkg_theme_codes_full_batch"][:10])
    diagnostics = _cross_feed_overlap(events_file, gkg_file)
    url_join = diagnostics[1]
    batch_join = diagnostics[0]
    context = f"""Official GDELT data dictionary context for semantic interpretation:
GDELT 2.0 Event file: one row is a coded dyadic event (Actor1 performs an action toward Actor2). EventCode is a hierarchical CAMEO action code; EventRootCode is a broad aggregation; QuadClass is 1 verbal cooperation, 2 material cooperation, 3 verbal conflict, 4 material conflict. SQLDATE is the event date. DATEADDED is when GDELT added the record, not when the event occurred. NumMentions/NumSources/NumArticles describe news coverage counts. GoldsteinScale is a theoretical impact score attached to the event type, not an observed outcome.
GDELT GKG 2.1 file: one record describes document-level extracted news metadata. V2.1DATE is the publication date used by GDELT; source collection ID defines how to interpret DocumentIdentifier (ID 1 means a web URL). SourceCommonName is the human-readable source label. Themes, locations, persons, organizations, amounts, counts, tone, and GCAM are extracted or dictionary-based signals, not verified facts. The codebook cautions that person/organization extraction can include false positives; do not infer individual-level conclusions.
The feeds were exported in the same 15-minute batch. The generic profiler accepted zero join hypotheses. Batch timestamps overlap {batch_join['distinct_overlap']}/{batch_join['left_distinct']} distinct values on each side and would create {batch_join['exact_join_row_pairs']} row pairs; this is batch coincidence and not an entity key. Exact event source-URL vs GKG document-identifier overlap is {url_join['distinct_overlap']}/{url_join['left_distinct']} distinct event URLs ({url_join['left_overlap_rate']:.1%}) and {url_join['distinct_overlap']}/{url_join['right_distinct']} GKG identifiers ({url_join['right_overlap_rate']:.1%}); below the profiler's 80% source coverage floor, so do not stage it as a relationship.
Full-batch aggregate EventRootCode counts: {top_roots}
Full-batch QuadClass counts: {quads}
Full-batch frequent GKG theme codes (counts are document occurrences): {top_themes}
Explain schema meanings only from these definitions and profile evidence. The aggregate distributions describe this one batch and are not classification accuracy, ground truth, or claims about underlying events. Do not create a detector, make individual or tactical assessments, or invent joins."""
    (root / "semantic-context.txt").write_text(context + "\n")
    normalization = {"normalization_version": "reflex.gdelt-normalization.v1",
        "delimiter": "tab", "source_files_have_headers": False,
        "event_fields_from_codebook_order": EVENT_FIELDS,
        "gkg_fields_from_codebook_order": GKG_FIELDS,
        "normalized_event_headers": EVENT_NORMALIZED + ["event_day_utc", "dateadded_utc"],
        "normalized_gkg_headers": GKG_NORMALIZED + ["gkg_published_at_utc", "record_batch_time_utc"],
        "timestamp_derivations": {"events.event_day_utc": "SQLDATE YYYYMMDD converted to UTC date",
            "events.dateadded_utc": "DATEADDED YYYYMMDDHHMMSS converted to UTC ISO-8601",
            "gkg.gkg_published_at_utc": "V2.1DATE YYYYMMDDHHMMSS converted to UTC ISO-8601",
            "gkg.record_batch_time_utc": "timestamp prefix of GKGRECORDID converted to UTC ISO-8601"},
        "source_urls_preserved_in": ["events.sourceurl", "gkg.document_identifier", "gkg.sharing_image_url",
            "gkg.related_image_urls", "gkg.social_image_embed_urls", "gkg.social_video_embed_urls"],
        "semantic_caveat": "Only column headers and timestamp encodings were normalized; source values were retained as strings.",
        "codebooks": {"event": EVENT_LOOKUP_URL, "gkg": GKG_LOOKUP_URL, "cameo_lookup": CAMEO_URL}}
    (root / "header-normalization.json").write_text(json.dumps(normalization, indent=2) + "\n")
    manifest = {"retrieved_at_utc": datetime.now(timezone.utc).isoformat(), "timestamp": timestamp,
        "sample_policy": f"first {sample_limit} rows in source order per feed; aggregate counts calculated over full archives",
        "sources": {"events": {**event_raw, "full_batch_rows": event_rows},
                    "gkg": {**gkg_raw, "full_batch_rows": gkg_rows},
                    "cameo_lookup": cameo_raw},
        "codebooks": {"event": EVENT_LOOKUP_URL, "gkg": GKG_LOOKUP_URL},
        "normalized_samples": [{"file": "normalized/events.tsv", "sample_rows": min(sample_limit, event_rows)},
                               {"file": "normalized/gkg.tsv", "sample_rows": min(sample_limit, gkg_rows)}],
        "aggregate_summary": "aggregate-categories.json; full-batch category counts",
        "semantic_context": "semantic-context.txt; data dictionary notes plus aggregate category evidence, no raw rows",
        "sample_profile_fingerprint": profile["source_fingerprint"]}
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return {"artifact_directory": str(root), "event_rows": event_rows, "gkg_rows": gkg_rows,
        "sample_limit": sample_limit, "source_profile_fingerprint": profile["source_fingerprint"],
        "event_root_categories": len(event_roots), "candidate_join_hypotheses": len(bundle.catalog.relationship_hypotheses),
        "semantic_context_characters": len(context)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timestamp", required=True, help="GDELT 15-minute UTC batch timestamp, YYYYMMDDHHMMSS")
    parser.add_argument("--output", required=True)
    parser.add_argument("--sample-limit", type=int, default=1000)
    args = parser.parse_args()
    print(json.dumps(fetch_sample(args.timestamp, args.output, sample_limit=args.sample_limit), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
