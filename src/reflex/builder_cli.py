"""Command-line conversational shell for local, review-first lens authoring."""

from __future__ import annotations

import argparse
import json

from .builder import BuilderSession
from .chat_providers import CodexProviderError, create_chat_provider


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="reflex builder", description=__doc__)
    parser.add_argument("--sample", help="historical JSONL event sample")
    parser.add_argument("--model", choices=("ollama", "deterministic", "codex"), default="ollama")
    parser.add_argument("--out", default="reflex-review-lens.json")
    parser.add_argument("--dataset", choices=("nyc-taxi", "office-temperature", "bpi2017"),
                        help="use a bundled real-data adapter and its existing example Lens")
    parser.add_argument("--source", help="local NAB CSV or BPI Challenge XES/XES.GZ source")
    parser.add_argument("--approved-config", help="saved review-only configuration used with --score-new")
    parser.add_argument("--score-new", help="score one normalized JSON event/case with an approved configuration")
    parser.add_argument("--goal", help="what should be reviewed")
    parser.add_argument("--rationale", help="why the review is useful")
    parser.add_argument("--review-rate", type=float, help="review budget rate (defaults to the existing example's value)")
    parser.add_argument("--reviewer-context", help="optional human correction to replay as a new version")
    parser.add_argument("--correction-review-rate", type=float,
                        help="revised review budget; required with --reviewer-context")
    parser.add_argument("--correction-event-id", action="append", default=[],
                        help="source event/case ID linked to the human correction; may be repeated")
    parser.add_argument("--correction-evidence", action="append", default=[],
                        help="source evidence ID linked to the correction; may be repeated")
    parser.add_argument("--correction-scope", default="heldout-review",
                        help="scope for the human correction candidate")
    parser.add_argument("--correction-valid-until",
                        help="optional timezone-aware ISO date/time for correction validity")
    parser.add_argument("--approve", action="store_true", help="explicitly approve and save the replayed version")
    args = parser.parse_args(argv)
    try:
        model = create_chat_provider(args.model)
    except CodexProviderError as error:
        print(json.dumps({"provider": "codex-cli", "error": str(error)}, indent=2))
        return 2
    if args.score_new:
        if not args.approved_config:
            parser.error("--score-new requires --approved-config")
        from .builder_datasets import DatasetBuilderSession
        session = DatasetBuilderSession.load_approved(args.approved_config, model)
        event = json.loads(open(args.score_new).read())
        row = session.feature_row_for_event(event)
        print(json.dumps({"dataset": session.dataset, "approved_version": session.version,
                          "event_id": event.get("event_id"), "result": session.score_new(row),
                          "review_only": True}, indent=2, default=str))
        return 0
    if args.dataset:
        if not args.source:
            parser.error("--dataset requires --source")
        from .builder_datasets import DatasetBuilderSession
        session = DatasetBuilderSession.load(args.dataset, args.source, model)
        try:
            print(model.reply([{"role": "user", "content":
                f"Introduce REFLEX Builder for {args.dataset}, describe the supplied data in plain language, and ask what should be reviewed."}]))
        except CodexProviderError as error:
            print(json.dumps({"error": str(error), "provider": model.provider_metadata()}, indent=2))
            return 2
        goal = args.goal or input("What should be reviewed? ").strip()
        rationale = args.rationale or input("Why should a reviewer see it? ").strip()
        report = session.propose(goal=goal, rationale=rationale, review_rate=args.review_rate)
        if args.reviewer_context:
            if args.correction_review_rate is None:
                parser.error("--reviewer-context requires --correction-review-rate so the correction has a reviewable effect")
            if not args.correction_event_id or not args.correction_evidence:
                parser.error("--reviewer-context also requires --correction-event-id and --correction-evidence")
            before = report
            # Refit the fixed registered candidate library with the human's
            # revised budget, then compare frozen held-out decisions.
            try:
                report = session.refine(reviewer_context=args.reviewer_context,
                                        review_rate=args.correction_review_rate,
                                        event_ids=tuple(args.correction_event_id),
                                        evidence_refs=tuple(args.correction_evidence),
                                        scope=args.correction_scope,
                                        valid_until=args.correction_valid_until)
            except CodexProviderError as error:
                print(json.dumps({"error": str(error), "provider": model.provider_metadata()}, indent=2))
                return 2
            before_ids = {r["event_id"] for r in before["holdout_predictions"] if r["is_anomaly"]}
            after_ids = {r["event_id"] for r in report["holdout_predictions"] if r["is_anomaly"]}
            report["revision_comparison"] = {
                "before_version": before["version"], "after_version": report["version"],
                "before_review_rate": before["review_rate"], "after_review_rate": report["review_rate"],
                "before_threshold": before["threshold"], "after_threshold": report["threshold"],
                "before_calibration_alerts": before["calibration_alerts"],
                "after_calibration_alerts": report["calibration_alerts"],
                "before_holdout_alerts": len(before_ids), "after_holdout_alerts": len(after_ids),
                "removed_alerts": len(before_ids - after_ids), "added_alerts": len(after_ids - before_ids),
                "before_holdout_alert_ids": sorted(before_ids),
                "after_holdout_alert_ids": sorted(after_ids),
                "heldout_ids_used_for_fitting": False,
                "interpretation": "Decision-volume comparison only; anomaly truth is unavailable or was withheld."}
        report["provider_metadata"] = (model.provider_metadata() if hasattr(model, "provider_metadata")
                                       else {"provider": args.model})
        print(json.dumps(report, indent=2, default=str))
        if args.approve:
            saved = session.approve(args.out)
            print(f"Explicit approval saved version {session.version}: {saved}")
        else:
            print("Review only: no version was approved or activated. Use --approve after reviewing this replay.")
        return 0
    if not args.sample:
        parser.error("provide --sample for JSONL authoring or --dataset and --source for a real-data adapter")
    session = BuilderSession(model=model)
    print(f"Loaded {session.load_jsonl(args.sample)} historical events.")
    try:
        print(model.reply([{"role": "user", "content": "Introduce this local REFLEX Builder in one sentence and ask me what I want reviewed."}]))
    except CodexProviderError as error:
        print(json.dumps({"error": str(error), "provider": model.provider_metadata()}, indent=2))
        return 2
    print("Describe the review goal and reason. The historical sample will fit and calibrate a detector; the review rate is its calibration budget.")
    values = {}
    for name in ("domain", "goal", "rationale", "source_field"):
        values[name] = input(f"{name.replace('_', ' ').title()}: ").strip()
    values["review_rate"] = float(input("Target calibration review rate (for example 0.10): ").strip())
    session.propose(**values)
    print(json.dumps({"proposal": session.spec.model_dump(mode="json"), "replay": session.replay,
                      "provider_metadata": (model.provider_metadata() if hasattr(model, "provider_metadata")
                                            else {"provider": args.model})}, indent=2))
    while True:
        command = input("Type refine field=value, approve, or quit: ").strip()
        if command == "quit":
            return 0
        if command == "approve":
            print(f"Saved {session.approve(args.out)}")
            return 0
        if command.startswith("refine ") and "=" in command:
            key, value = command[7:].split("=", 1)
            try:
                if key == "review_rate":
                    value = float(value)
                session.refine(**{key: value})
                print(json.dumps({"proposal": session.spec.model_dump(mode="json"), "replay": session.replay}, indent=2))
            except (ValueError, TypeError) as error:
                print(f"Cannot refine: {error}")
            continue
        print("Use refine field=value, approve, or quit.")


__all__ = ["main"]
