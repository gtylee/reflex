from datetime import datetime, timezone

import pytest

from reflex.core.storage import StateStore
from reflex.feedback import FeedbackKnowledge, ReviewerFeedback, replay_quarter_close


def feedback():
    return ReviewerFeedback(
        feedback_id="fb-1", context="Quarter-close payments are ordinarily higher.",
        event_ids=("evt-1",), evidence_refs=("sample:evt-1",),
        domain="payment-exception", scope="payments", valid_from=datetime(2025, 1, 1, tzinfo=timezone.utc),
        provenance="reviewer:alice",
    )


def test_feedback_candidate_requires_replay_then_explicit_approval(tmp_path):
    state = StateStore(tmp_path / "state.sqlite")
    workflow = FeedbackKnowledge(state)
    item = feedback()
    workflow.record(item)
    candidate = workflow.propose(item)
    assert state.get("knowledge", "active-feedback-revision") is None
    with pytest.raises(ValueError, match="replay"):
        workflow.approve(candidate, reviewer_id="alice")
    replayed = workflow.record_replay(candidate, {"labels_used_for_fitting": False})
    assert state.get("knowledge", "active-feedback-revision") is None
    approved = workflow.approve(replayed, reviewer_id="alice")
    assert approved.status == "approved"
    assert state.get("knowledge", "active-feedback-revision")["feedback_id"] == "fb-1"
    assert len(state.audit("knowledge")) == 5
    state.close()


def test_feedback_model_cannot_expand_registered_condition(tmp_path):
    class BadModel:
        def reply(self, _messages):
            return '{"condition":"python_exec", "decision":"run_action"}'

    workflow = FeedbackKnowledge(StateStore(tmp_path / "state.sqlite"))
    with pytest.raises(ValueError, match="unsupported feedback"):
        workflow.propose(feedback(), model=BadModel())


def test_feedback_model_can_select_only_the_registered_condition(tmp_path):
    class BoundedModel:
        def reply(self, _messages):
            return '{"condition":"period_tag_equals_quarter_close", "decision":"suppress_review"}'

    candidate = FeedbackKnowledge(StateStore(tmp_path / "state.sqlite")).propose(
        feedback(), model=BoundedModel())
    assert candidate.condition == "period_tag_equals_quarter_close"
    assert candidate.status == "proposed"


def test_quarter_close_replay_reports_fpr_and_recall_without_fit_labels():
    rows = [
        {"event_id": "false-positive", "attributes": {"period_tag": "quarter_close"}},
        {"event_id": "true-positive", "attributes": {"period_tag": "regular"}},
        {"event_id": "true-negative", "attributes": {"period_tag": "regular"}},
    ]
    report = replay_quarter_close(rows, {"false-positive", "true-positive"}, {"true-positive"})
    assert report["before"]["false_positive_rate"] == 0.5
    assert report["after"]["false_positive_rate"] == 0
    assert report["before"]["recall"] == report["after"]["recall"] == 1
    assert report["labels_used_for_fitting"] is False


def test_feedback_validity_window_must_be_ordered():
    with pytest.raises(ValueError, match="valid_until"):
        ReviewerFeedback(
            feedback_id="bad-date", context="Quarter-close payments are higher.",
            event_ids=("evt-1",), evidence_refs=("sample:evt-1",),
            domain="payment-exception", scope="payment-exception",
            valid_from=datetime(2025, 2, 1, tzinfo=timezone.utc),
            valid_until=datetime(2025, 1, 1, tzinfo=timezone.utc), provenance="reviewer",
        )
