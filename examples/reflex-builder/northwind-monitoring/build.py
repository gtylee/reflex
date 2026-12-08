"""Build and replay an evidence-linked Northwind completed-order shipment lens."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path

from reflex.core import build_lens_package, load_lens_package
from reflex.review import build_lens_review_report
from reflex.review_html import render_lens_review_html

from lens import CANDIDATES, FEATURE_METADATA, feature_row
from source import load_completed_orders
from review_context import review_context, workload_summary
from replay import run_stream
from dashboard import add_evidence_sections
from candidate_audit import compare_typical_times

# Calendar boundaries declared before fitting; equal completion dates remain
# together. Feature windows may start before a boundary because the observation
# is available and scored only at the recorded shipment completion date.
CHECK = datetime(1997, 7, 1, tzinfo=timezone.utc)
CAL = datetime(1997, 10, 1, tzinfo=timezone.utc)
EVAL = datetime(1998, 2, 1, tzinfo=timezone.utc)
REVIEW_RATE = .05


def _save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def _partitions(events):
    return tuple([event for event in events if predicate(event.event_time)] for predicate in (
        lambda t: t < CHECK, lambda t: CHECK <= t < CAL, lambda t: CAL <= t < EVAL,
        lambda t: t >= EVAL))


def build(data: Path, sql: Path, out: Path, *, stream=True):
    events, source_receipt = load_completed_orders(data, sql)
    fit, selection, calibration, held = _partitions(events)
    out.mkdir(parents=True, exist_ok=False)
    _save(out/"source-receipt.json", source_receipt)
    package = build_lens_package(fit_rows=[feature_row(e) for e in fit],
        selection_rows=[feature_row(e) for e in selection], calibration_rows=[feature_row(e) for e in calibration],
        candidates=CANDIDATES, goal="Review completed orders whose order-to-shipment time is unusually long",
        calibration_rate=REVIEW_RATE, source_fingerprint=source_receipt["source_fingerprint"],
        feature_metadata=FEATURE_METADATA)
    package.save(out/"lens.json")
    package = load_lens_package(out/"lens.json", CANDIDATES)
    # Score held-back cases only after loading the frozen artefact. Northwind
    # has no independent anomaly labels.
    rows = [feature_row(e) for e in held]
    observations = package.score(rows)
    with (out/"order-scores.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(("order_id", "order_date", "shipment_date", "line_count", "shipper_id", "days_to_ship",
                         "expected_days", "excess_days", "threshold_days", "review", "peer", "observation_id", "evidence_ids"))
        for event, obs in zip(held, observations, strict=True):
            value = obs.value
            writer.writerow((event.attributes["order_id"], event.attributes["order_date"], event.event_time.date().isoformat(),
                event.attributes["line_count"], event.attributes["shipper_id"], value["features"]["days_to_ship"],
                value["expected_days"], value["score"], value["threshold"], value["is_anomaly"], value["peer"],
                obs.observation_id, json.dumps(obs.supporting_event_ids)))
    with (out/"held-back-completed-orders.jsonl").open("w", encoding="utf-8") as f:
        for event in held:
            f.write(event.model_dump_json()+"\n")
    report = build_lens_review_report(package, observations)
    report["limitations"].extend(("Microsoft Northwind is a teaching sample, not a live or representative retail process.",
        "Scoring occurs at recorded shipment completion, not before shipment or at delivery. The historical snapshot does not expose when line/shipper records were changed; these are assumed available at completion.",
        f"{source_receipt['unavailable_shipment_date_count']} orders with missing shipment dates abstained; no lateness inferred.",
        "No independent anomaly labels; counts are review workload, not precision/recall. No cause or SLA breach inferred."))
    report["source_mapping_receipt"] = source_receipt
    diagnostics = compare_typical_times([feature_row(e) for e in fit], [feature_row(e) for e in selection])
    original_losses = [row["median_absolute_error_days"] for row in diagnostics["results"]
                       if row["participated_in_frozen_selection"]]
    package_losses = [row["loss"] for row in package.manifest["candidate_selection"]]
    if sorted(original_losses) != sorted(package_losses):
        raise RuntimeError("audit comparisons differ from frozen candidate selection")
    report["candidate_audit"] = diagnostics
    _save(out/"candidate-audit.json", diagnostics)
    # Recompute calibration tie count and show actual review denominator.
    calibration_scores = package.score([feature_row(e) for e in calibration])
    ties = sum(obs.value["score"] == package.threshold for obs in calibration_scores)
    stream_summary = run_stream(out/"lens.json", held, observations, out/"stream") if stream else None
    report["stream_replay"] = stream_summary
    report["workload_summary"] = workload_summary(report)
    _save(out/"review-report.json", report)
    html = render_lens_review_html(report, context=review_context(package, report))
    (out/"review-dashboard.html").write_text(
        add_evidence_sections(html, report, held, observations, stream_summary=stream_summary), encoding="utf-8")
    summary = {"source_fingerprint": source_receipt["source_fingerprint"],
        "orders": source_receipt["orders"], "completed_orders": len(events),
        "abstained_missing_shipment": source_receipt["unavailable_shipment_date_count"],
        "time_blocks": {name: {"count": len(block), "first_completed": block[0].event_time.date().isoformat(),
            "last_completed": block[-1].event_time.date().isoformat()} for name, block in (
            ("fit",fit),("selection",selection),("calibration",calibration),("held_back",held))},
        "candidate_selection": package.manifest["candidate_selection"], "selected_candidate": package.manifest["candidate_ref"],
        "package_sha256": package.manifest["package_sha256"], "version": package.version,
        "score_definition": "positive calendar days beyond fitted historical median",
        "calibration_review_target": REVIEW_RATE, "threshold_days": package.threshold,
        "calibration_ties_not_flagged": ties, "calibration_flags": package.manifest["calibration_alert_count"],
        "held_back_flags": sum(obs.value["is_anomaly"] for obs in observations), "held_back_count": len(observations),
        "top_examples": [dict(order=obs.subject, score=obs.value["score"], observed=obs.value["features"]["days_to_ship"],
             expected=obs.value["expected_days"], flagged=obs.value["is_anomaly"], evidence=obs.supporting_event_ids)
             for obs in sorted(observations,key=lambda obs: (-obs.value["score"],obs.subject))[:5]],
        "fit_diagnostics": package.manifest["fit_diagnostics"], "label_status": "No independent anomaly labels; no accuracy claim.",
        "stream_replay": stream_summary, "candidate_audit": diagnostics}
    _save(out/"summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True, help="six-table discovery CSV folder")
    parser.add_argument("--sql", type=Path, required=True, help="exact pinned Northwind SQL source")
    parser.add_argument("--out", type=Path, required=True, help="new output workspace (not repository data)")
    parser.add_argument("--skip-stream", action="store_true", help="build/review only, no listener demonstration")
    args = parser.parse_args()
    result = build(args.data, args.sql, args.out, stream=not args.skip_stream)
    print(json.dumps({k: result[k] for k in ("orders","completed_orders","abstained_missing_shipment","time_blocks",
        "selected_candidate","threshold_days","calibration_flags","held_back_flags","held_back_count","top_examples")},indent=2))
