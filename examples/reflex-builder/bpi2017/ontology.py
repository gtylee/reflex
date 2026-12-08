"""Profile the real BPI XES structure and declare the reviewed application mapping."""

from __future__ import annotations

from collections import Counter
from hashlib import sha256
from pathlib import Path
import gzip
import xml.etree.ElementTree as ET

from lens import FEATURE_METADATA


def _attributes(element):
    return {child.attrib["key"]: child for child in element if "key" in child.attrib}


def profile_xes(source: Path):
    """Measure trace/event fields directly from the archive, without a semantic model."""
    if not source.name.lower().endswith((".xes", ".xes.gz")):
        raise ValueError("ontology demonstration requires the original BPI XES archive")
    opener = gzip.open if source.name.lower().endswith(".gz") else open
    traces = 0
    events = 0
    case_ids = set()
    trace_keys, event_keys = Counter(), Counter()
    activities = set()
    type_map = {}
    trace_sizes = []
    raw_case_fields = Counter()
    with opener(source, "rb") as stream:
        for _, element in ET.iterparse(stream, events=("end",)):
            if element.tag.rsplit("}", 1)[-1] != "trace":
                continue
            traces += 1
            trace = _attributes(element)
            trace_keys.update(trace.keys())
            chosen = next((field for field in ("case:concept:name", "concept:name") if field in trace), None)
            if chosen:
                raw_case_fields[chosen] += 1
                case_ids.add(trace[chosen].attrib.get("value", ""))
            count = 0
            for row in element:
                if row.tag.rsplit("}", 1)[-1] != "event":
                    continue
                count += 1
                events += 1
                attrs = _attributes(row)
                event_keys.update(attrs.keys())
                for key, value in attrs.items():
                    type_map.setdefault(key, set()).add(value.tag.rsplit("}", 1)[-1])
                if "concept:name" in attrs:
                    activities.add(attrs["concept:name"].attrib.get("value", ""))
            trace_sizes.append(count)
            element.clear()
    if not traces or not events or "" in case_ids or len(case_ids) != traces:
        raise ValueError("source has missing or empty traces/case IDs")
    return {
        "source_sha256": sha256(source.read_bytes()).hexdigest(),
        "trace_count": traces, "unique_case_ids": len(case_ids), "event_count": events,
        "trace_case_fields": dict(raw_case_fields), "trace_field_counts": dict(trace_keys),
        "event_field_counts": dict(event_keys),
        "event_field_types": {key: sorted(types) for key, types in sorted(type_map.items())},
        "distinct_activity_values": len(activities),
        "min_events_per_trace": min(trace_sizes), "max_events_per_trace": max(trace_sizes),
    }


def ontology_report(profile):
    """Explain measured physical facts separately from the explicit BPI mapping.

    No automatic ontology model was invoked. Mapping definitions are the
    adapter's declared semantic interpretation used by the fitted package.
    """
    n = profile["event_count"]
    counts = profile["event_field_counts"]
    raw_case_fields = ", ".join(profile["trace_case_fields"])
    types = profile["event_field_types"]
    facts = [
        {"label": "Application traces", "value": f'{profile["trace_count"]:,}'},
        {"label": "Distinct trace case IDs", "value": f'{profile["unique_case_ids"]:,}'},
        {"label": "Timestamped activity records in the archive", "value": f'{n:,}'},
        {"label": "Event rows per trace", "value": f'{profile["min_events_per_trace"]}–{profile["max_events_per_trace"]}'},
        {"label": "Distinct activity names", "value": f'{profile["distinct_activity_values"]:,}'},
        {"label": "Event activity field present", "value": f'{counts.get("concept:name", 0):,} of {n:,}'},
        {"label": "Event timestamp field present", "value": f'{counts.get("time:timestamp", 0):,} of {n:,}'},
        {"label": "Event resource field present", "value": f'{counts.get("org:resource", 0):,} of {n:,}'},
        {"label": "Physical field types (activity / time / resource)",
         "value": " / ".join(", ".join(types.get(key, [])) for key in
                             ("concept:name", "time:timestamp", "org:resource"))},
    ]
    mappings = [
        {"source": f"XES trace {raw_case_fields}",
         "meaning": "Application identifier; one trace groups one application's history.",
         "relationship": "Application → many event records, through trace nesting; not a guessed join between files.",
         "status": "Explicit adapter mapping; unique trace IDs checked"},
        {"source": "event concept:name",
         "meaning": "Recorded activity name, not a customer outcome label or root-cause explanation.",
         "relationship": "An activity belongs to one containing application trace.",
         "status": "Explicit adapter mapping"},
        {"source": "event time:timestamp",
         "meaning": "Timestamp for the recorded step, normalized to UTC; differences converted to hours.",
         "relationship": "Orders activities within an application and supports elapsed-time calculations.",
         "status": "Explicit adapter mapping"},
        {"source": "event org:resource",
         "meaning": "Recorded resource identifier; not assumed to identify only human staff.",
         "relationship": "A recorded resource may occur in many events; no separate resource table is joined.",
         "status": "Explicit adapter mapping; nonempty IDs counted"},
        {"source": "End of archived trace",
         "meaning": "Historical observation boundary; replay adapter issues a separately marked closure receipt.",
         "relationship": "One completion per application after all selected eligible activity records arrive.",
         "status": "Demo closure rule, not inferred production closure semantics"},
    ]
    return {
        "source": "Public BPI Challenge 2017 XES event log. Profile computed directly from the raw archive.",
        "facts": facts,
        "mappings": mappings,
        "derived_features": [{"label": row["label"], "recipe": row["source_recipe"], "unit": row["unit"]}
                             for row in FEATURE_METADATA],
        "limitations": ("Deterministic physical profiling and explicit application-owned mappings reviewed for this demo. "
                        "No LLM auto-ontology inference was run; the mapping is not evidence of causal relationships or a "
                        "production closure contract. Unknown fields are not assigned business meanings."),
        "profile": profile,
    }
