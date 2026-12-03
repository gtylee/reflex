"""Versioned reviewer knowledge and approval-gated policy revisions.

Reviewer feedback remains evidence, not executable code. A proposer may select
only a fixed, typed condition; a candidate affects scoring only after replay
and explicit approval into the knowledge namespace.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from .core.models.base import FrozenModel
from .core.storage import StateStore


class ReviewerFeedback(FrozenModel):
    feedback_id: str = Field(min_length=1)
    context: str = Field(min_length=8, max_length=2000)
    event_ids: tuple[str, ...] = Field(min_length=1)
    evidence_refs: tuple[str, ...] = Field(min_length=1)
    domain: Literal["payment-exception", "portfolio-news"]
    scope: str = Field(min_length=1, max_length=200)
    valid_from: datetime
    valid_until: datetime | None = None
    provenance: str = Field(min_length=1, max_length=500)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    model_config = ConfigDict(frozen=True, extra="forbid")

    @model_validator(mode="after")
    def validate_validity(self):
        if self.valid_until is not None and self.valid_until < self.valid_from:
            raise ValueError("valid_until must be on or after valid_from")
        return self


class FeedbackRevision(FrozenModel):
    """Restricted candidate: a known event context may be excluded from alerts."""

    candidate_id: str = Field(min_length=1)
    feedback_id: str
    condition: Literal["period_tag_equals_quarter_close"]
    decision: Literal["suppress_review"]
    status: Literal["proposed", "replayed", "approved"] = "proposed"
    replay: dict | None = None


class FeedbackKnowledge:
    """Auditable proposal lifecycle backed by REFLEX's versioned StateStore."""

    def __init__(self, state: StateStore):
        self.state = state

    def record(self, feedback: ReviewerFeedback) -> int:
        return self.state.set("knowledge", f"reviewer-feedback:{feedback.feedback_id}",
                              feedback.model_dump(mode="json"), "reviewer feedback recorded")

    def propose(self, feedback: ReviewerFeedback, model=None) -> FeedbackRevision:
        # LLM output is parsed as a small schema and checked against a strict
        # allowlist; it cannot invent predicates, code, tools, or actions.
        allowed = {"condition": "period_tag_equals_quarter_close",
                   "decision": "suppress_review"}
        if model is not None:
            prompt = ("Return JSON with exactly keys condition and decision. Choose only from: "
                      f"{json.dumps(allowed)}. Reviewer context: {feedback.context}")
            reply = model.reply([{"role": "user", "content": prompt}])
            parsed = json.loads(reply)
        else:
            parsed = allowed
        if parsed != allowed:
            raise ValueError("unsupported feedback revision; only the registered quarter-close review condition is allowed")
        candidate = FeedbackRevision(candidate_id=f"feedback-revision:{feedback.feedback_id}",
                                     feedback_id=feedback.feedback_id, **parsed)
        self.state.set("knowledge", candidate.candidate_id, candidate.model_dump(mode="json"),
                       "feedback revision proposed; pending replay and approval")
        return candidate

    def record_replay(self, candidate: FeedbackRevision, evidence: dict) -> FeedbackRevision:
        if evidence.get("labels_used_for_fitting") is not False:
            raise ValueError("replay evidence must confirm evaluator labels were not used for fitting")
        updated = candidate.model_copy(update={"status": "replayed", "replay": evidence})
        self.state.set("knowledge", candidate.candidate_id, updated.model_dump(mode="json"),
                       "candidate replayed; approval still required")
        return updated

    def approve(self, candidate: FeedbackRevision, *, reviewer_id: str) -> FeedbackRevision:
        saved = self.state.get("knowledge", candidate.candidate_id, {})
        if saved.get("status") != "replayed" or not saved.get("replay"):
            raise ValueError("replay is required before explicit approval")
        if not reviewer_id.strip():
            raise ValueError("reviewer identity is required for approval")
        approved = FeedbackRevision.model_validate(saved).model_copy(update={"status": "approved"})
        self.state.set("knowledge", candidate.candidate_id, approved.model_dump(mode="json"),
                       f"candidate explicitly approved by {reviewer_id}")
        self.state.set("knowledge", "active-feedback-revision", approved.model_dump(mode="json"),
                       f"active revision promoted by {reviewer_id}")
        return approved


def replay_quarter_close(events: list[dict], predictions: set[str], labels: set[str],
                         feedback: ReviewerFeedback | None = None) -> dict:
    """Replay a registered context condition; labels are only read for scoring."""
    def in_scope(row: dict) -> bool:
        if feedback is None:
            return True
        event_domain = "payment-exception" if row.get("event_type") == "payment.review" else "portfolio-news"
        if event_domain != feedback.domain or feedback.scope != feedback.domain:
            return False
        try:
            timestamp = datetime.fromisoformat(row["event_time"].replace("Z", "+00:00"))
        except (KeyError, ValueError, TypeError):
            return False
        return timestamp >= feedback.valid_from and (feedback.valid_until is None or timestamp <= feedback.valid_until)

    filtered = {row["event_id"] for row in events
                if row.get("attributes", {}).get("period_tag") == "quarter_close" and in_scope(row)}
    after = predictions - filtered
    negatives = {row["event_id"] for row in events} - labels

    def metrics(result: set[str]) -> dict:
        tp = len(result & labels)
        fp = len(result - labels)
        fn = len(labels - result)
        return {"precision": tp / (tp + fp) if tp + fp else 0,
                "recall": tp / (tp + fn) if tp + fn else None,
                "false_positive_rate": fp / len(negatives) if negatives else 0,
                "alerts": len(result)}

    return {"before": metrics(predictions), "after": metrics(after),
            "suppressed_context_count": len(filtered), "labels_used_for_fitting": False,
            "evaluation_labels_opened_after_predictions": True}

