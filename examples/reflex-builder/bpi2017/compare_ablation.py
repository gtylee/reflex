"""Reproduce the serving BPI evidence, then stage the feature/grouping ablation."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

from threadpoolctl import threadpool_limits

from build import collect_cases, temporal_blocks
from compare_candidates import _check_replay
from feature_ablation import compare_ablation
from lens import CANDIDATES
from reflex.core import load_lens_package
from reflex.review_html import render_lens_review_html
from review_context import context_for_report


def run(source: Path, package_path: Path, report_path: Path, scores_path: Path, output: Path):
    """Preserve the saved source, package, candidate diagnostics and workflow receipts."""
    if output.exists():
        raise ValueError("ablation output directory must be new")
    inputs = (source, package_path, report_path, scores_path)
    hashes = {str(path): sha256(path.read_bytes()).hexdigest() for path in inputs}
    package = load_lens_package(package_path, CANDIDATES)
    report = json.loads(report_path.read_text())
    if hashes[str(source)] != package.manifest["source_fingerprint"]:
        raise ValueError("source archive differs from serving package")
    profile = report.get("ontology", {}).get("profile", {})
    if profile and profile.get("source_sha256") != hashes[str(source)]:
        raise ValueError("recorded ontology differs from source archive")
    rows, _ = collect_cases(source)
    with threadpool_limits(limits=1):
        result = compare_ablation(package, *temporal_blocks(rows), ontology_profile=profile)
    _check_replay(report, result, scores_path)
    if any(sha256(path.read_bytes()).hexdigest() != hashes[str(path)] for path in inputs):
        raise ValueError("source, package or replay changed during ablation")
    output.mkdir(parents=True, exist_ok=False)
    (output / "feature-ablation.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    combined = {**report, "feature_ablation": result,
                "workload_summary": {"eligible": report["replay"]["observation_count"],
                                     "point_flags": report["replay"]["alert_count"],
                                     "eligible_unit": "completed applications"}}
    report_name = "workflow-review-report.json" if "bau" in report else "review-report.json"
    (output / report_name).write_text(json.dumps(combined, indent=2, allow_nan=False) + "\n")
    (output / "review-dashboard.html").write_text(
        render_lens_review_html(combined, context=context_for_report(combined)), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("scores", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    demo = run(args.source, args.package, args.report, args.scores, args.output)
    print(demo["summary"])
    print(json.dumps([{key: row[key] for key in ("key", "selection_proxy", "calibration_reviews", "heldback_reviews",
                       "overlap_with_approved", "long_duration_reviews")} for row in demo["rows"]], indent=2))
