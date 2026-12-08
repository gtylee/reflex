"""Stage the cheaper context-only variability-residual lens without rewriting the archive."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from reflex.core import load_lens_package
from reflex.core.models.features import EventWindowFeatures
from reflex.review import build_lens_review_report
from reflex.review_html import render_lens_review_html

from market_regime_build import save,replay,bau_result,market_comparisons,_write_predictions
from market_lens import CANDIDATES
from market_source import FEATURES
from market_review_context import review_context


def _rows(path):
    with path.open() as stream:
        return [EventWindowFeatures(subject=row["series"],cohort=row["series"],
                window_start=datetime.fromisoformat(row["window_start"]),
                window_end=datetime.fromisoformat(row["window_end"]),
                feature_values={key:float(row[key]) for key in FEATURES},
                supporting_event_ids=tuple(json.loads(row["evidence_ids"])),event_count=60)
                for row in csv.DictReader(stream)]


def _flags(path):
    with path.open() as stream:
        return {(row["series"],row["window_start"]) for row in csv.DictReader(stream)
                if row["is_anomaly"]=="True"}


def enrich(report):
    revision=report["fit_diagnostics"]["staging_revision"]
    report["temporal_contract"]={
        "summary":"A review of realized residuals after a completed hour; the first-half reference uses no second-half returns.",
        "fields":[{"label":"Context","value":"First 30 closes, 29 returns; no inter-half boundary return"},
                  {"label":"Assessment time","value":"Second half complete, final minute label + one minute"},
                  {"label":"Reference training","value":"Fit then select/refit, calibrate separately; packages frozen before archived holdout"},
                  {"label":"Staging","value":"Cheap context model staged after reviewing the archived holdout; fresh acceptance pending"}],
        "limitations":"A completed forecast-error review, not a forward trading signal. No independent anomaly labels or human review."}
    metrics=report["fit_diagnostics"]["candidate_comparison_and_cost"]
    report["candidate_diagnostics"]={
        "summary":"Original time-separated candidate selection and locked holdout. Context is now staged; signature flags were a subset.",
        "rows":[{"label":r["candidate"],"selection_proxy":f"{r['selection_penalized_log_mae']:.8f}",
                "calibration_reviews":r["calibration_flags"],"heldback_reviews":r["heldback_flags"],
                "score_ms_per_case":r["raw_score_latency"]["median_ms"],
                "fit_seconds":r["build_calibration_seconds"],
                "note":f"Raw selection loss {r['selection_unpenalized_log_mae']:.6f}; heldback loss {r['heldback_balanced_log_mae']:.6f}. No labels."}
               for r in metrics]}
    report["bau"]["observation_grain"]="window"
    return report


def reframe(archive,out):
    """All candidates were locked before the original heldback scoring; this is post-hoc staging."""
    out.mkdir(parents=True,exist_ok=False)
    report_path=archive/"review-report.json"
    old_report=json.loads(report_path.read_text())
    package=load_lens_package(archive/"candidate-context-v1.json",CANDIDATES)
    package.save(out/"lens.json")
    rows=_rows(archive/"heldback-scores.csv")
    observations=package.score(rows)
    flags={(r.subject,r.window_start.isoformat()) for r,o in zip(rows,observations,strict=True) if o.value["is_anomaly"]}
    context_flags=_flags(archive/"heldback-context-v1.csv")
    signature_flags=_flags(archive/"heldback-signature-v1.csv")
    if flags!=context_flags:
        raise ValueError("new context replay does not reproduce archived locked candidate")
    result=replay(out,rows,observations)
    report=build_lens_review_report(package,observations)
    diag=report["fit_diagnostics"]
    old_diag=old_report["fit_diagnostics"]
    for key in ("candidate_comparison_and_cost","feature_extraction_cost","source_profile"):
        diag[key]=old_diag[key]
    diag["runtime_replay"]=result
    diag["representative_market_comparisons"]=market_comparisons(rows,observations)
    revision={"status":"staged context-only candidate; original selection retained in archive; fresh independent future review pending",
        "previous_selected":old_report["candidate_selection"]["selected_candidate"],
        "staged_candidate":package.manifest["candidate_ref"],
        "previous_report_sha256":sha256(report_path.read_bytes()).hexdigest(),
        "archive_source_fingerprint":old_report["source_fingerprint"],
        "context_flags":len(context_flags),"signature_flags":len(signature_flags),
        "shared_flags":len(context_flags & signature_flags),
        "signature_only":len(signature_flags-context_flags),"context_only":len(context_flags-signature_flags),
        "original_candidate_selection":old_report["candidate_selection"],
        "rationale":"Complexity surcharge nearly tied; all signature flagged hours also flagged by simple earlier-context model. No independent anomaly labels; no claim that either flag is correct. Stage cheap context alternative for review, not automatic live approval."}
    diag["staging_revision"]=revision
    report["ontology"]=old_report["ontology"]
    report["bau"]=bau_result(result)
    report["bau"]["observation_grain"]="window"
    report["limitations"].extend(["Completed-half-hour forecast residual review only, not a volatility-regime detector.",
        "The context-only lens is staged after reviewing the earlier heldback experiment. A new, untouched period is needed for prospective comparison.",
        "No independently labeled anomaly, human approval, or trading claim. Original package/report unchanged."])
    enrich(report)
    save(out/"review-report.json",report);save(out/"staging-revision.json",revision)
    _write_predictions(out/"heldback-scores.csv",rows,observations)
    save(out/"runtime-replay.json",result)
    (out/"review-dashboard.html").write_text(render_lens_review_html(report,context=review_context(report)))
    (out/"lens-semantics.md").write_text(
        f"# Staged cheaper context lens: {package.version}\n\n"
        f"Source fingerprint: {report['source_fingerprint']}\n\n"
        f"Frozen threshold: {package.threshold:.16g}. Human approval pending; staged after archive review.\n\n"+
        Path(__file__).with_name("SEMANTICS.md").read_text())
    return revision


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive",required=True,type=Path);parser.add_argument("--out",required=True,type=Path)
    args=parser.parse_args();print(json.dumps(reframe(args.archive,args.out),indent=2))
