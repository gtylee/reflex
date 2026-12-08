"""Profile the raw BPI source and replay real held-back traces through the local listener."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

from bau import run
from bau_source import read_selected, select_cases
from ontology import ontology_report, profile_xes
from reflex.review_html import render_lens_review_html
from review_context import context_for_report


def build_workflow(source: Path, historical_report: Path, package: Path, output: Path):
    """Use the exact immutable historical report and fitted package as inputs."""
    report = json.loads(historical_report.read_text())
    fingerprint = sha256(source.read_bytes()).hexdigest()
    if fingerprint != report["source_fingerprint"]:
        raise ValueError("archive identity differs from historical review")
    profile = profile_xes(source)
    ontology = ontology_report(profile)
    selected = select_cases(report)
    traces = read_selected(source, [row["subject"] for row in selected])
    bau = run(traces, package, report, output / "bau")
    return save_workflow(report, ontology, bau, output)


def save_workflow(report, ontology, bau, output: Path):
    """Publish local, static playback evidence; do not refit or alter the input report."""
    if report["source_fingerprint"] != ontology["profile"]["source_sha256"]:
        raise ValueError("ontology source differs from historical replay")
    if report["lens"]["package_sha256"] != bau["package_sha256"]:
        raise ValueError("BAU lens differs from historical replay")
    output.mkdir(parents=True, exist_ok=True)
    combined = {**report, "ontology": ontology, "bau": bau}
    (output / "workflow-review-report.json").write_text(json.dumps(combined, indent=2) + "\n")
    (output / "review-dashboard.html").write_text(
        render_lens_review_html(combined, context=context_for_report(combined)), encoding="utf-8")
    return combined


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("historical_report", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = build_workflow(args.source, args.historical_report, args.package, args.output)
    print(json.dumps({"batch_match": result["bau"]["batch_match"], "runtime_model_calls": 0,
                      "batches": [{key: row[key] for key in ("label", "source_records", "completed_cases", "reviews")}
                                  for row in result["bau"]["batches"]]}, indent=2))
