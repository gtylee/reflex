import json

from reflex.cli import main as reflex_main
from reflex.ontology_lifecycle import OntologyLifecycle


class QueuedChat:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def reply(self, _messages):
        self.calls += 1
        return json.dumps(self.replies.pop(0))

    def provider_metadata(self):
        return {"provider": "mock-codex-cli", "model": "gpt-6-luna",
                "calls_used": self.calls, "calls_succeeded": self.calls}


def _minimal_proposal(*, open_questions=()):
    return {"ontology_id": "event-map", "ontology_version": "1",
        "entities": [{"entity_id": "event", "label": "Event", "source_table": "events",
            "table_evidence": "The source contains event records.", "fields": {
                "id": {"source_field": "event_id", "meaning": "Record identity", "evidence": "Physical source column."},
                "amount": {"source_field": "amount", "meaning": "Recorded value", "evidence": "Physical source column."}}}],
        "derived_measures": [], "relationships": [], "open_questions": list(open_questions)}


def test_lifecycle_cli_evolves_schema_replays_and_requires_explicit_approval(tmp_path, capsys):
    workspace = tmp_path / "lifecycle-demo"
    assert reflex_main(["ontology", "lifecycle", "demo", "--workspace", str(workspace)]) == 0
    report = json.loads(capsys.readouterr().out)

    assert report["authoring_provider"].startswith("deterministic-demo-test-double")
    assert report["first_candidate"]["status"] == "staged"
    assert report["first_candidate"]["active"] is False
    assert report["duplicate_authoring_request"]["duplicate_authoring_request"] is True
    assert report["duplicate_authoring_request"]["candidate_id"] == report["first_candidate"]["candidate_id"]
    assert report["first_dependent_replay"]["status"] == "passed"
    assert set(report["first_dependent_replay"]["dependent_reactions"]) == {"fields", "relationships"}
    assert report["first_approval"]["status"] == "approved"

    evolution = report["schema_evolution"]
    assert evolution["status"] == "schema_changed"
    assert report["prior_version_after_change"]["safe_for_current_source"] is False
    assert report["stale_candidate_replay_rejected"] is True
    assert report["second_dependent_replay"]["status"] == "passed"
    assert report["second_candidate_before_approval"]["status"] == "validated"
    assert report["second_candidate_before_approval"]["active"] is False
    assert report["second_candidate_before_approval"]["safe_for_current_source_before_activation"] is False
    assert report["second_approval"]["status"] == "approved"
    assert report["identical_retry"]["status"] == "unchanged"
    assert report["identical_retry"]["duplicate"] is True
    assert report["final_status"]["safe_for_current_source"] is True
    assert report["ledger_event_counts"]["ontology.source.snapshot"] == 2
    assert report["ledger_event_counts"]["ontology.authoring.requested"] == 2
    assert report["external_actions"] is False


def test_lifecycle_luna_default_records_clarification_then_stages_only_after_resolution(tmp_path, monkeypatch):
    import reflex.ontology_lifecycle as module
    data = tmp_path / "events.csv"
    data.write_text("event_id,amount\nE1,10\nE2,20\n", encoding="utf-8")
    chat = QueuedChat([_minimal_proposal(open_questions=("What does amount represent?",)),
                       _minimal_proposal()])
    selected = []

    def provider_factory(**kwargs):
        selected.append(kwargs)
        return chat

    monkeypatch.setattr(module, "CodexCliChat", provider_factory)
    lifecycle = OntologyLifecycle(tmp_path / "lifecycle", "clarification-case")
    lifecycle.profile([data])
    rejected = lifecycle.stage(goal="Map the source fields for review.")
    assert rejected["status"] == "rejected"
    assert "What does amount represent?" in rejected["reason"]
    assert list((tmp_path / "lifecycle" / "candidates").glob("*.json")) == []
    rejection_paths = list((tmp_path / "lifecycle" / "authoring-rejections").glob("*.json"))
    assert len(rejection_paths) == 1
    assert json.loads(rejection_paths[0].read_text())["candidate_staged"] is False

    staged = lifecycle.stage(goal="Map the source fields for review.",
        clarification="amount is the source's recorded payment value")
    assert staged["status"] == "staged"
    assert staged["approval_required"] is True and staged["active"] is False
    assert selected == [{"model": "gpt-6-luna", "max_calls": 1, "timeout": 180}] * 2
    assert lifecycle.replay(staged["candidate_id"])["status"] == "passed"
    before_approval = lifecycle.status()
    assert before_approval["safe_for_current_source"] is False
    candidate = next(item for item in before_approval["candidates"] if item["candidate_id"] == staged["candidate_id"])
    assert candidate["status"] == "validated" and candidate["active"] is False
    assert lifecycle.approve(staged["candidate_id"])["status"] == "approved"
