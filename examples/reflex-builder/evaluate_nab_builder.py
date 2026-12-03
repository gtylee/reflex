"""Score frozen Builder predictions against published NAB incident windows.

This evaluator is intentionally separate from authoring: its label file is
read only after each Builder output has been saved.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


def stamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def evaluate(report_path: Path, labels_path: Path) -> dict:
    report = json.loads(report_path.read_text())
    labels = json.loads(labels_path.read_text())
    dataset = report["dataset"]
    key = {"nyc-taxi": "realKnownCause/nyc_taxi.csv",
           "office-temperature": "realKnownCause/ambient_temperature_system_failure.csv"}.get(dataset)
    if key is None:
        return {"dataset": dataset, "status": "no independent anomaly labels available",
                "precision_recall": "not measurable"}
    windows = [(stamp(start), stamp(end)) for start, end in labels[key]]
    predictions = report["holdout_predictions"]
    time_by_id = {row["event_id"]: stamp(row["event_time"]) for row in predictions}
    first, last = min(time_by_id.values()), max(time_by_id.values())
    eligible = [(start, end) for start, end in windows if end >= first and start <= last]

    def match_ids(ids: set[str]) -> dict:
        matched_windows = [sum(start <= at <= end for event_id, at in time_by_id.items()
                               if event_id in ids) > 0 for start, end in eligible]
        flagged_inside = sum(start <= time_by_id[event_id] <= end for event_id in ids
                             for start, end in eligible)
        return {"flagged_events": len(ids), "flagged_event_window_overlaps": flagged_inside,
                "eligible_windows": len(eligible), "windows_with_any_flag": sum(matched_windows)}

    final_ids = {row["event_id"] for row in predictions if row["is_anomaly"]}
    result = {"dataset": dataset, "label_file_sha256": hashlib.sha256(labels_path.read_bytes()).hexdigest(),
              "heldout_period": [first.isoformat(), last.isoformat()],
              "label_unit": "time windows, not individual event truth",
              "final_policy": match_ids(final_ids),
              "warning": "Window overlap is a coverage check, not precision/recall; points outside windows are not individually labeled."}
    if dataset == "nyc-taxi" and "revision_comparison" in report:
        before = set(report["revision_comparison"]["before_holdout_alert_ids"])
        result["before_revision"] = match_ids(before)
        result["after_revision"] = match_ids(final_ids)
    if dataset == "office-temperature":
        queued = {case["evidence"][0] for case in report["review_workload"]["cases"] if case["queued"]}
        result["queued_case_openings"] = len(queued)
        result["queued_cases_in_windows"] = sum(any(start <= time_by_id[event_id] <= end for start, end in eligible)
                                                 for event_id in queued)
        result["queued_windows_hit"] = sum(any(start <= time_by_id[event_id] <= end for event_id in queued)
                                           for start, end in eligible)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("labels", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    result = evaluate(args.report, args.labels)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
