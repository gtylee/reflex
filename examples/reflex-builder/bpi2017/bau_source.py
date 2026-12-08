"""Select reproducible real held-back BPI traces and normalize arrival receipts."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from pathlib import Path

from reflex.core.models.events import Event, NativeEvent, stable_id
from reflex.experiments.log_adapters import read_bpi2017
from build import _Case, OUTCOME_ACTIVITIES

SOURCE = "public.bpi2017.archive-replay"


def select_cases(report):
    """Select two different flagged examples and one same-group unflagged example."""
    flagged = report["flagged_examples_by_driver"][:2]
    if len(flagged) != 2:
        raise ValueError("two archived flagged driver examples are required")
    same_group = [row for row in report.get("unflagged_examples", [])
                  if row["group"] == flagged[1]["group"]]
    if not same_group:
        same_group = [row for row in report.get("comparable_unflagged_examples", [])
                      if row["group"] == flagged[1]["group"]]
    if not same_group:
        raise ValueError("a same-group archived nonflagged example is required")
    normal = min(same_group, key=lambda item: item["score"])
    selected = [*flagged, normal]
    if len({row["subject"] for row in selected}) != 3:
        raise ValueError("selected traces must be distinct")
    return selected


def read_selected(source: Path, case_ids: list[str]):
    selected = set(case_ids)
    traces = defaultdict(list)
    for event in read_bpi2017(source):
        if event.entity_ids[0] in selected:
            traces[event.entity_ids[0]].append(event)
    if set(traces) != selected:
        raise ValueError("the archive is missing one or more held-back case IDs")
    return {case_id: traces[case_id] for case_id in case_ids}


def batch_reference(events: list[Event]):
    """Re-use the offline BPI builder, independently of the intake/reaction path."""
    case = _Case(events[0].entity_ids[0])
    for event in events:
        case.add(event)
    return case.row()


def normalise_trace(events: list[Event]):
    case_id = events[0].entity_ids[0]
    eligible = sorted((event for event in events if event.event_type not in OUTCOME_ACTIVITIES),
                      key=lambda event: (event.event_time, event.event_id))
    if len(eligible) < 3 or len({event.event_time for event in eligible}) < 2:
        raise ValueError("selected trace needs at least three eligible activities at distinct times")
    activities = [NativeEvent(
        event_id=event.event_id, event_type="application.activity", event_time=event.event_time,
        entity_ids=(case_id,), source=SOURCE,
        attributes={"application_id": case_id, "activity_name": event.event_type,
                    "resource_id": event.attributes.get("org:resource")},
        provenance={**dict(event.provenance), "source": event.source, "archived_public_record": True},
    ) for event in eligible]
    first = min(event.event_time for event in events)
    final = max(events, key=lambda event: (event.event_time, event.event_id))
    end = final.event_time if final.event_time > first else first + timedelta(microseconds=1)
    # This is a demo-inserted end-of-archive signal, not an inferred live closure.
    # No outcome category is copied into the completed-case scoring features.
    closure = NativeEvent(
        event_id=stable_id(SOURCE, case_id, "archive-closure"), event_type="application.closed",
        event_time=end, entity_ids=(case_id,), source=SOURCE,
        attributes={"application_id": case_id, "source_first_time": first.isoformat()},
        provenance={"archived_public_record": False, "synthetic_archive_closure": True,
                    "last_record_id": final.event_id},
    )
    return activities, closure


def arrivals(traces):
    """Separate real activity delivery from explicit synthetic transport faults.

    First batch opens all cases, second closes two, third closes the last.
    An intentional activity reorder, repeated identical record, and one
    post-closure synthetic late copy exercise the real adapter's receipt rules.
    """
    values = [normalise_trace(events) for events in traces.values()]
    first_parts = []
    tails = []
    for activities, closure in values:
        split = max(2, len(activities) // 2)
        first_parts.append(activities[:split])
        tails.append((activities[split:], closure))
    # Prefer later timestamp followed by earliest, not just equal-time ties.
    first = first_parts[0]
    later_index = next((index for index, item in enumerate(first) if item.event_time > first[0].event_time), None)
    if later_index is None:
        raise ValueError("first selected half lacks distinct times for the out-of-order receipt")
    first[0], first[later_index] = first[later_index], first[0]
    one = [item for part in first_parts for item in part]
    two = [*tails[0][0], tails[0][1], *tails[1][0], tails[1][1], one[0]]
    original = first[0]
    late = original.model_copy(update={
        "event_id": stable_id(SOURCE, original.event_id, "synthetic-late-copy"),
        "provenance": {**dict(original.provenance), "archived_public_record": False,
                       "synthetic_transport_fault": "post-closure copy for late-evidence test",
                       "copied_from_raw_event_id": original.event_id},
    })
    three = [*tails[2][0], tails[2][1], late]
    return [one, two, three]
