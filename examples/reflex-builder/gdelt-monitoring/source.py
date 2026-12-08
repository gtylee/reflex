"""Bounded aggregate-only normalization of one complete GDELT GKG release."""
from __future__ import annotations

import csv
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from hashlib import file_digest
from io import TextIOWrapper
from pathlib import Path
from zipfile import ZipFile

from reflex.core.models.events import NativeEvent, stable_id

EVENT_TYPE = "gdelt.publisher_coverage"
SCHEMA = "gdelt.publisher_coverage@1"
MAX_ROWS = 50_000
MAX_UNCOMPRESSED_BYTES = 256 * 1024 * 1024


def aggregate_batch(archive: Path) -> tuple[tuple[NativeEvent, ...], dict]:
    """Count GKG records, not events or truth claims, by source and release.

    The raw GKG 2.1 codebook has 27 ordered fields. Read only record identity,
    release timestamp, source label, document identifier (quality count only),
    and legacy themes. No article text, URL, location, person or imagery
    enters the output. This accepts one complete release archive, never a
    truncated sample.
    """
    if archive.stat().st_size > MAX_UNCOMPRESSED_BYTES:
        raise ValueError("GKG archive exceeds bounded input size")
    with archive.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    groups: dict[str, list[tuple[str, bool]]] = defaultdict(list)
    ids, documents, batches = set(), set(), set()
    missing_themes = 0
    with ZipFile(archive) as zipped:
        files = [member for member in zipped.infolist() if not member.is_dir()]
        if len(files) != 1 or files[0].file_size > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("expected one bounded GKG export member")
        with TextIOWrapper(zipped.open(files[0]), encoding="utf-8", newline="") as stream:
            for row in csv.reader(stream, delimiter="\t", quoting=csv.QUOTE_NONE):
                if len(row) != 27:
                    raise ValueError("GKG 2.1 rows must have exactly 27 fields")
                record_id, timestamp, collection, publisher, document_id = row[:5]
                if (not record_id.strip() or record_id in ids or not publisher.strip()
                        or collection != "1" or not document_id.strip()):
                    raise ValueError("missing/duplicate record identity or non-WEB GKG record")
                if len(ids) >= MAX_ROWS:
                    raise ValueError("GKG batch exceeds bounded row count")
                at = datetime.strptime(timestamp, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
                if at.minute % 15 or at.second:
                    raise ValueError("GKG batch timestamp must be on a 15-minute boundary")
                batches.add(at)
                if len(batches) != 1:
                    raise ValueError("source contains multiple release timestamps")
                ids.add(record_id)
                documents.add(document_id)
                themes = row[7]
                missing_themes += not bool(themes)
                economic = any(tag.startswith("ECON_") for tag in themes.split(";") if tag)
                groups[publisher].append((record_id, economic))
    if not ids:
        raise ValueError("empty GKG export")
    end, = batches
    start = end - timedelta(minutes=15)
    def aggregate_event(publisher: str, records: list[tuple[str,bool]]) -> NativeEvent:
        values = {"publisher": publisher, "record_count": len(records),
                  "economic_record_count": sum(economic for _,economic in records),
                  "window_start": start.isoformat()}
        return NativeEvent(event_id=stable_id(SCHEMA,end.isoformat(),publisher),
            event_type=EVENT_TYPE,event_time=end,entity_ids=(publisher,),
            schema_ref=SCHEMA,source="gdelt.gkg.aggregate",
            attributes=values,payload=values,
            provenance={"source_archive_sha256": digest, "batch_timestamp_utc": end.isoformat(),
                        "record_ids": sorted(record_id for record_id,_ in records),
                        "recipe": "gkg-2.1-web-exact-ECON-prefix-v1"})
    events=tuple(aggregate_event(publisher,records) for publisher,records in sorted(groups.items()))
    return events, {
        "source_archive_sha256": digest, "archive_bytes": archive.stat().st_size,
        "window_start_utc": start.isoformat(), "release_timestamp_utc": end.isoformat(),
        "row_count": len(ids), "unique_record_ids": len(ids),
        "unique_document_ids": len(documents), "missing_legacy_themes": missing_themes,
        "publisher_count": len(groups),
        "economic_record_count": sum(event.attributes["economic_record_count"] for event in events),
        "grain": "GKG WEB source-label × release, counting unique GKG record IDs",
        "time_semantics": "release timestamp; not verified publication or event time",
        "source_note": "Exact ECON_ prefix in legacy Themes; missing themes count as untagged, not proof of topic absence.",
    }
