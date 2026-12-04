import hashlib
import json

from reflex.stream_cli import demo
from reflex.streaming import AppendOnlyJsonlSource, StreamCheckpointStore


def test_append_only_source_holds_incomplete_and_rejects_prefix_edits(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_bytes(b'{"event_id":"x","event_type":"payment.review","event_time":"2026-12-04T10:00:00Z","attributes":{"amount":3}}')
    source = AppendOnlyJsonlSource("local-test", path)
    batch = source.read(byte_offset=0, line_number=0, prefix_sha256=hashlib.sha256(b"").hexdigest())
    assert batch.records == ()
    assert batch.incomplete_tail_bytes > 0
    path.write_bytes(path.read_bytes() + b"\n")
    batch = source.read(byte_offset=0, line_number=0, prefix_sha256=hashlib.sha256(b"").hexdigest())
    assert len(batch.records) == 1
    committed_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    path.write_bytes(b"#" + path.read_bytes()[1:])
    try:
        source.read(byte_offset=batch.records[0].next_offset, line_number=1,
                    prefix_sha256=committed_hash)
    except ValueError as error:
        assert "committed source prefix changed" in str(error)
    else:
        raise AssertionError("edited committed prefix should fail closed")


def test_stream_demo_releases_batches_retries_and_pauses_schema_drift(tmp_path):
    assert demo(tmp_path / "demo") == 0
    report = json.loads((tmp_path / "demo" / "demo-report.json").read_text())
    assert [row["processed"] for row in report["released_batches"]] == [4, 4, 4]
    assert report["unchanged_retry"]["processed"] == 0
    assert report["duplicate_retry"]["duplicates"] == 1
    assert report["late_event"]["late_arrivals"] == 1
    assert report["incomplete_record_pending"]["incomplete_tail_bytes"] > 0
    assert report["incomplete_record_completed"]["processed"] == 1
    assert report["schema_change_pause"]["status"] == "pending_schema_review"
    assert report["batch_baseline_matches"] is True
    assert report["model_calls_at_runtime"] == 0
    assert report["external_actions"] is False
    assert report["final_status"]["processed_count"] == 14
    assert report["final_status"]["duplicate_count"] == 1


def test_stream_status_is_durable(tmp_path):
    store = StreamCheckpointStore(tmp_path / "streams.sqlite")
    state = store.register(agent_id="agent", source_id="source", source_path="/tmp/source.jsonl",
        config_path="/tmp/config.json", sample_path="/tmp/sample.jsonl", profile="test", agent_version="1",
        config_sha256="abc", event_ledger_path="/tmp/events.duckdb", runtime_state_path="/tmp/state.sqlite",
        proposed_schema={"event_type":"payment.review"})
    assert state["status"] == "pending_schema_review"
    digest = state["pending_schema_sha256"]
    store.approve_schema("agent", "source", digest, "Reviewed the test source schema")
    assert StreamCheckpointStore(tmp_path / "streams.sqlite").get("agent", "source")["status"] == "ready"
