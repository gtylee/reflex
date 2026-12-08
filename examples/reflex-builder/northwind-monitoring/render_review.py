"""Rerender a frozen Northwind receipt without fitting, scoring or replaying events."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from types import SimpleNamespace

from reflex.core import load_lens_package
from reflex.core.models.events import NativeEvent
from reflex.review_html import render_lens_review_html
from lens import CANDIDATES
from dashboard import add_evidence_sections
from review_context import review_context


def render(receipt: Path, report_path: Path, output: Path):
    report = json.loads(report_path.read_text())
    package = load_lens_package(receipt / "lens.json", CANDIDATES)
    if package.manifest["package_sha256"] != report["lens"]["package_sha256"]:
        raise ValueError("saved report refers to a different package")
    held = [NativeEvent.model_validate_json(row) for row in
            (receipt/"held-back-completed-orders.jsonl").read_text().splitlines()]
    with (receipt/"order-scores.csv").open(newline="") as f:
        scores = list(csv.DictReader(f))
    observations = []
    by_id = {}
    for event, row in zip(held, scores, strict=True):
        evidence = tuple(json.loads(row["evidence_ids"]))
        if (str(event.attributes["order_id"]) != row["order_id"] or
                event.event_id not in evidence or row["review"] not in {"True", "False"}):
            raise ValueError("saved score does not refer to its source order")
        observation = SimpleNamespace(subject=event.entity_ids[0], observation_id=row["observation_id"],
            value={"features":{"days_to_ship":float(row["days_to_ship"])},
                   "expected_days":float(row["expected_days"]),"score":float(row["excess_days"]),
                   "threshold":float(row["threshold_days"]),"is_anomaly":row["review"]=="True"})
        observations.append(observation)
        by_id[observation.observation_id] = observation
    flagged = [obs for obs in observations if obs.value["is_anomaly"]]
    if (len(observations) != report["replay"]["observation_count"] or
            len(flagged) != report["replay"]["alert_count"]):
        raise ValueError("saved report and score table counts differ")
    for row in report["flagged_examples"]:
        obs = by_id[row["observation_id"]]
        if (not obs.value["is_anomaly"] or obs.value["features"]["days_to_ship"] != row["feature_values"]["days_to_ship"]
                or obs.value["score"] != row["score"]):
            raise ValueError("saved exemplar differs from the score table")
    stream_summary = json.loads((receipt/"stream"/"stream-report.json").read_text())
    if stream_summary != report["stream_replay"]:
        raise ValueError("saved report refers to different BAU receipts")
    html = render_lens_review_html(report, context=review_context(package, report))
    output.write_text(add_evidence_sections(html,report,held,observations,stream_summary=stream_summary),encoding="utf-8")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt",type=Path,required=True)
    parser.add_argument("--report",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    print(render(args.receipt,args.report,args.out))
