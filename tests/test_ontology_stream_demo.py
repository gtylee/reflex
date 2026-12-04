import json

from reflex.ontology_stream_demo import run


def test_unfamiliar_logistics_ontology_stream_acceptance(tmp_path):
    result = run(tmp_path)
    assert result["provider"]["name"] == "scripted deterministic test double"
    assert result["provider"]["calls"] == 2
    assert result["profile_evidence"]["delay_amount"]["unit_hint"] is None
    assert result["clarification_exchange"]["staged"] is False
    assert "hours" in result["clarification_exchange"]["human_clarification"]
    assert result["approval"]["status"] == "approved"
    assert result["released_batch_counts"] == [8, 8, 8]
    assert result["runtime_restarted_after_batch"] == 1
    assert result["batch_decisions_match"] is True
    assert result["label_metrics"]["rows"] == 24
    assert result["label_metrics"]["recall"] == 1.0
    assert result["duplicate_retry"]["duplicates"] == 1
    assert result["late_arrival_count"] == 1
    assert result["schema_change_review"]["status"] == "pending_schema_review"
    assert result["revision_v2"]["status"] == "staged"
    assert result["serving_version_during_revision"] == result["approval"]["version"]
    assert result["runtime_model_calls"] == 0
    assert result["external_actions"] is False
    report = json.loads(open(result["artifacts"]["report"], encoding="utf-8").read())
    assert report["label_metrics"] == result["label_metrics"]
