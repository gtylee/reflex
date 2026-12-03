"""Run `uv run python examples/lab_feedback_demo.py` for feedback replay."""

from datetime import datetime, timezone
import json
from tempfile import TemporaryDirectory
from pathlib import Path

from reflex.core.storage import StateStore
from reflex.feedback import FeedbackKnowledge, ReviewerFeedback, replay_quarter_close
from reflex.lab import _stress, generate_synthetic_events, run_lab


def main() -> None:
    rows = generate_synthetic_events("payment-exception", seed=23, count=2000)
    report = run_lab(domain="payment-exception", events=rows)
    heldout, labels, _ = _stress("payment-exception", rows[-200:], "feature_shift")
    predictions = set(report["scenarios"]["feature_shift"]["metrics"]["typed_review_policy"]["predictions"])
    feedback = ReviewerFeedback(
        feedback_id="payment-quarter-close-001",
        context="Ordinary settled payments rise near quarter close; review should account for this seasonal context.",
        event_ids=tuple(row["event_id"] for row in heldout[:3]),
        evidence_refs=("synthetic-payment-review-sample:quarter-close",),
        domain="payment-exception", scope="payment-exception",
        valid_from=datetime(2025, 1, 1, tzinfo=timezone.utc),
        valid_until=datetime(2025, 12, 31, tzinfo=timezone.utc),
        provenance="human reviewer demonstration",
    )
    evidence = replay_quarter_close(heldout, predictions, labels, feedback)
    with TemporaryDirectory() as directory:
        state = StateStore(Path(directory) / "feedback.sqlite")
        workflow = FeedbackKnowledge(state)
        workflow.record(feedback)
        proposal = workflow.propose(feedback)
        replayed = workflow.record_replay(proposal, evidence)
        approved = workflow.approve(replayed, reviewer_id="demo-reviewer")
        result = {"feedback": feedback.model_dump(mode="json"), "replay": evidence,
                  "promoted_status": approved.status,
                  "knowledge_audit_entries": len(state.audit("knowledge"))}
        output = Path("reports/reflex-lab/feedback-quarter-close-demo.json")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))
        state.close()


if __name__ == "__main__":
    main()
