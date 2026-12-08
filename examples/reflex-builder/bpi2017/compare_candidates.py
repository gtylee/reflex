"""Compare staged BPI alternatives against the unchanged saved package and replay."""
from __future__ import annotations

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path

from threadpoolctl import threadpool_limits

from build import collect_cases, temporal_blocks
from candidate_diagnostics import _case_ids_digest, compare
from lens import CANDIDATES
from reflex.core import load_lens_package
from reflex.review_html import render_lens_review_html
from review_context import context_for_report


def _check_replay(report, candidate, scores_path):
    if (report["lens"]["package_sha256"] != candidate["approved_package_sha256"] or
        report["source_fingerprint"] != candidate["source_fingerprint"]):
        raise ValueError("diagnostic source/package differs from the saved review")
    if report.get("bau") and report["bau"]["package_sha256"] != candidate["approved_package_sha256"]:
        raise ValueError("diagnostic package differs from the recorded BAU package")
    ids, flags = set(), set()
    with scores_path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            subject = row["case_id"]
            value = row["is_anomaly"].casefold()
            if subject in ids or value not in {"true", "false"}:
                raise ValueError("duplicate or invalid held-back score row")
            ids.add(subject)
            if value == "true":
                flags.add(subject)
    approved_flags = set(candidate["approved_heldback_review_case_ids"])
    if (flags != approved_flags or _case_ids_digest(ids) != candidate["heldback_case_ids_sha256"] or
        len(ids) != candidate["splits"]["heldback"]["cases"] or
        report["replay"]["alert_count"] != len(flags) or report["replay"]["observation_count"] != len(ids)):
        raise ValueError("diagnostic K-means flags differ from the exact saved held-back replay")


def run(source: Path, package_path: Path, report_path: Path, scores_path: Path, output: Path):
    """Input files are immutable; write new diagnostic artifacts only to a new directory."""
    inputs = (source, package_path, report_path, scores_path)
    if output.exists():
        raise ValueError("diagnostics output directory must be new")
    hashes = {str(path): sha256(path.read_bytes()).hexdigest() for path in inputs}
    package = load_lens_package(package_path, CANDIDATES)
    report = json.loads(report_path.read_text())
    if hashes[str(source)] != package.manifest["source_fingerprint"]:
        raise ValueError("source archive differs from the saved Lens package")
    rows, _ = collect_cases(source)
    with threadpool_limits(limits=1):
        diagnostics = compare(package, *temporal_blocks(rows))
    _check_replay(report, diagnostics, scores_path)
    if any(sha256(path.read_bytes()).hexdigest() != hashes[str(path)] for path in inputs):
        raise ValueError("saved package, source or replay changed while comparing candidates")
    output.mkdir(parents=True, exist_ok=False)
    (output / "candidate-diagnostics.json").write_text(json.dumps(diagnostics, indent=2, allow_nan=False) + "\n")
    combined = {**report, "candidate_diagnostics": diagnostics}
    report_name = "workflow-review-report.json" if "bau" in report else "review-report.json"
    (output / report_name).write_text(json.dumps(combined, indent=2, allow_nan=False) + "\n")
    (output / "review-dashboard.html").write_text(
        render_lens_review_html(combined, context=context_for_report(combined)), encoding="utf-8")
    return diagnostics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("scores", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = run(args.source, args.package, args.report, args.scores, args.output)
    print(result["summary"])
    print(json.dumps([{name: row[name] for name in ("method", "selection_proxy", "calibration_reviews",
          "heldback_reviews", "overlap_with_approved", "seed_agreement_jaccard", "fit_seconds",
          "score_ms_per_case", "score_p95_ms_per_case")} for row in result["rows"]], indent=2))
