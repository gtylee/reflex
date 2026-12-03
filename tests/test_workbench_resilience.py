"""Bounded resilience acceptance checks for local event ingestion and approvals.

Ordering contract: committed input is durable; exact duplicate IDs are idempotent;
conflicting reuse of an ID is rejected; late/reordered input is accepted. Replay
order is canonical event_time then event_id, not arrival order. There is no
watermark or promise of source completeness.
"""

from contextlib import closing
import json
import multiprocessing

import pytest

from reflex import workbench
from reflex.core.storage import EventStore
from reflex.news_watch.source import source_event
from reflex.workbench_soak import run_soak


def event(event_id: str, at: str, amount: int = 10):
    value = source_event({"source_name": "test", "title": event_id,
                          "link": "https://example.invalid/" + event_id,
                          "published_date": at, "description": "local synthetic fixture"}, "test")
    return value.model_copy(update={"event_id": event_id,
                                    "attributes": {**value.attributes, "amount": amount}})


def _interrupted_ingest(path: str, committed, continue_ingest):
    with closing(EventStore(path)) as store:
        store.add_events([event("evt-b", "2026-01-03T02:00:00Z")])
        committed.set()
        continue_ingest.wait(30)
        store.add_events([event("evt-d", "2026-01-03T03:00:00Z")])


def test_kill_restart_duplicate_late_and_reordered_event_ingestion(tmp_path):
    path = str(tmp_path / "resilience.duckdb")
    committed = multiprocessing.Event()
    continue_ingest = multiprocessing.Event()
    worker = multiprocessing.Process(target=_interrupted_ingest,
                                     args=(path, committed, continue_ingest))
    worker.start()
    assert committed.wait(10), "writer did not commit its first ingestion batch"
    worker.terminate()  # Stop between batches, then recover the durable ledger.
    worker.join(10)
    assert not worker.is_alive()

    delayed = [event("evt-d", "2026-01-03T03:00:00Z"),
               event("evt-a", "2026-01-03T01:00:00Z"),
               event("evt-c", "2026-01-03T02:00:00Z"),
               event("evt-b", "2026-01-03T02:00:00Z")]
    with closing(EventStore(path)) as store:
        assert store.count_native_events() == 1
        assert store.add_events(delayed) == 3  # evt-b duplicate is idempotent.
        rows = store.native_events()
        assert [row.event_id for row in rows] == ["evt-a", "evt-b", "evt-c", "evt-d"]
        assert store.add_events([event("evt-b", "2026-01-03T02:00:00Z")]) == 0
        with pytest.raises(ValueError, match="already exists with different content"):
            store.add_events([event("evt-b", "2026-01-03T02:00:00Z", amount=999)])
        assert store.count_native_events() == 4


def test_two_independent_workers_keep_shared_ingestion_consistent():
    result = run_soak(300, 2, seconds=.05)
    assert result["errors"] == []
    assert result["accepted_unique_events"] == 300
    assert result["duplicate_replays"] >= 300
    assert result["restart_continuity"] is True
    assert result["replay_rows"] == 300


def test_approved_policy_runs_when_conversation_provider_is_unavailable(monkeypatch):
    # This direct state test proves scoring does not call the authoring provider
    # after an approved typed configuration has been saved.
    import tempfile
    from pathlib import Path
    from http.server import ThreadingHTTPServer
    import threading
    from urllib.request import Request, urlopen

    with tempfile.TemporaryDirectory() as directory:
        old_dir, old_history = workbench.WORKBENCH_DIR, workbench.WATCH_HISTORY
        workbench.WORKBENCH_DIR = Path(directory) / "agents"
        workbench.WATCH_HISTORY = Path(directory) / "news"
        token = workbench._store().bootstrap_admin()[1]
        with workbench._LOCK:
            workbench._AGENTS.clear()
            workbench._SESSIONS.clear()
        server = ThreadingHTTPServer(("127.0.0.1", 0), workbench.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        def post(path, body):
            req = Request(base + path, data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"}, method="POST")
            with urlopen(req, timeout=20) as response:
                return json.loads(response.read())
        try:
            created = post("/api/agents", {"profile": "payment-exception",
                "goal": "Review unusually large payment exceptions",
                "rationale": "Rare high values deserve a human investigation.",
                "provider": "deterministic", "review_rate": .2})
            agent_id = created["agent_id"]
            post(f"/api/agents/{agent_id}/approve", {})
            record = workbench._restore_agent(agent_id)
            record["provider"] = "codex"  # Provider becomes unavailable after approval.
            workbench._save_agent(record)
            with workbench._LOCK:
                workbench._AGENTS.clear()
                workbench._SESSIONS.clear()
            def unavailable(*args, **kwargs):
                raise RuntimeError("provider unavailable")
            monkeypatch.setattr(workbench, "CodexCliChat", unavailable)
            scored = post(f"/api/agents/{agent_id}/score", {"event": {
                "event_id": "offline-after-approval", "event_type": "payment.review",
                "event_time": "2026-12-03T12:00:00Z", "entity_ids": ["account"],
                "attributes": {"amount": 420}}})
            assert scored["result"]["review_only"] is True
            assert scored["result"]["event_id"] == "offline-after-approval"
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            workbench.WORKBENCH_DIR, workbench.WATCH_HISTORY = old_dir, old_history
            with workbench._LOCK:
                workbench._AGENTS.clear()
                workbench._SESSIONS.clear()
