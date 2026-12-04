"""End-to-end checks for the localhost Workbench API and review flow."""

from http.server import ThreadingHTTPServer
from contextlib import closing
import json
import multiprocessing
import threading
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import pytest

from reflex import workbench
from reflex.core.storage import EventStore
from reflex.news_watch.source import source_event

API_TOKEN = ""


@pytest.fixture
def local_ui(monkeypatch, tmp_path):
    global API_TOKEN
    monkeypatch.setattr(workbench, "WORKBENCH_DIR", tmp_path / "workbench")
    monkeypatch.setattr(workbench, "WATCH_HISTORY", tmp_path / "no-history")
    with workbench._LOCK:
        workbench._AGENTS.clear()
        workbench._SESSIONS.clear()
    API_TOKEN = workbench._store().bootstrap_admin()[1]
    server = ThreadingHTTPServer(("127.0.0.1", 0), workbench.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        yield base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def get(base, path):
    with urlopen(Request(base + path, headers={"Authorization": f"Bearer {API_TOKEN}"}), timeout=10) as response:
        return response.status, response.headers, response.read()


def get_as(base, path, token):
    with urlopen(Request(base + path, headers={"Authorization": f"Bearer {token}"}), timeout=10) as response:
        return response.status, response.headers, response.read()


def post(base, path, payload, token=None):
    request = Request(base + path, data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json", "Authorization": f"Bearer {token or API_TOKEN}"}, method="POST")
    with urlopen(request, timeout=20) as response:
        return response.status, json.loads(response.read())


def _serve_shared_workbench(directory, ready, stop):
    workbench.WORKBENCH_DIR = type(workbench.ROOT)(directory)
    workbench._STORES.clear()
    server = ThreadingHTTPServer(("127.0.0.1", 0), workbench.Handler)
    server.timeout = .2
    ready.put(server.server_port)
    try:
        while not stop.is_set():
            server.handle_request()
    finally:
        server.server_close()


def test_workbench_payment_journey_stages_reviews_approves_scores_and_revises(local_ui):
    status, headers, html = get(local_ui, "/")
    assert status == 200 and b"REFLEX Workbench" in html and b"Download governance bundle" in html
    assert b"How ontology discovery becomes a REFLEX step" in html
    assert b"not an ontology editor inside Workbench" in html
    assert b"domain adapter must still map it into features" in html
    assert b"whose live use is not verified here" in html
    assert b"Stale candidates fail closed" in html and b"explicit approval" in html
    assert headers["Content-Security-Policy"]
    _, profiles_headers, profiles_body = get(local_ui, "/api/profiles")
    profiles = json.loads(profiles_body)
    assert {"payment-exception", "portfolio-news", "live-news"} <= {p["id"] for p in profiles}
    assert profiles_headers["Content-Security-Policy"]

    status, created = post(local_ui, "/api/agents", {
        "profile": "payment-exception", "name": "Payment review demo",
        "goal": "Review unusually large payment exceptions",
        "rationale": "Rare high values deserve a human check.",
        "provider": "deterministic", "review_rate": .2})
    assert status == 201 and created["status"] == "staged"
    agent_id = created["agent_id"]
    detail = json.loads(get(local_ui, f"/api/agents/{agent_id}")[2])
    assert detail["report"]["replay"]["event_count"] == 25
    assert detail["report"]["replay"]["examples"]
    _, chat = post(local_ui, f"/api/agents/{agent_id}/chat", {
        "message": "How should I interpret this calibration review budget?"})
    assert chat["conversation"]["user"].startswith("How should")
    detail = json.loads(get(local_ui, f"/api/agents/{agent_id}")[2])
    assert len(detail["conversation"]) == 1
    assert detail["agent"]["status"] == "staged"  # Chat does not alter or approve scoring.

    _, approved = post(local_ui, f"/api/agents/{agent_id}/approve", {})
    assert approved["status"] == "approved"
    _, scored = post(local_ui, f"/api/agents/{agent_id}/score", {"event": {
        "event_id": "workbench-new-payment", "event_type": "payment.review",
        "event_time": "2026-12-03T12:00:00Z", "entity_ids": ["acct-demo"],
        "attributes": {"amount": 420, "status": "exception"}}})
    assert scored["result"]["review_only"] is True
    assert scored["result"]["action"] in {"review", "record"}

    source_id = detail["report"]["replay"]["examples"][0]["event"]["event_id"]
    _, revision = post(local_ui, f"/api/agents/{agent_id}/feedback", {
        "event_id": source_id, "context": "This large event is an expected scheduled settlement.",
        "review_rate": .1})
    assert revision["agent"]["status"] == "staged revision"
    assert revision["feedback"]["status"] == "replayed_pending_approval"
    _, finalized = post(local_ui, f"/api/agents/{agent_id}/feedback/approve", {})
    assert finalized["agent"]["status"] == "approved"
    assert finalized["feedback"]["status"] == "approved"
    assert {a["agent_id"] for a in json.loads(get(local_ui, "/api/agents")[2])} == {agent_id}

    status, _, body = get(local_ui, f"/api/agents/{agent_id}/governance")
    bundle = json.loads(body)
    assert status == 200 and workbench.verify_governance_bundle(bundle)
    assert bundle["agent"]["agent_id"] == agent_id
    assert bundle["reaction"]["sha256"] and bundle["policy"]["sha256"]
    assert bundle["approval"]["version"] == "v2"
    assert bundle["reviewer_feedback"]["recorded_at"]
    assert bundle["reviewer_feedback"]["approved_at"]
    tampered = json.loads(json.dumps(bundle))
    tampered["agent"]["goal"] = "altered"
    assert not workbench.verify_governance_bundle(tampered)


def test_workbench_taxi_reuses_nab_adapter_and_limits_bind(local_ui):
    if not workbench.TAXI_SOURCE.is_file():
        pytest.skip("local NAB NYC taxi source is not installed")
    _, created = post(local_ui, "/api/agents", {
        "profile": "nyc-taxi", "goal": "Review unexpectedly quiet taxi demand",
        "rationale": "Sudden quiet periods may need investigation.",
        "provider": "deterministic", "review_rate": .01})
    assert created["status"] == "staged"
    detail = json.loads(get(local_ui, f"/api/agents/{created['agent_id']}")[2])
    assert detail["report"]["dataset"] == "nyc-taxi"
    assert detail["report"]["split_counts"]["fit"] > 0
    assert detail["report"]["split_counts"]["holdout"] > 0
    assert "not individual event labels" in detail["report"]["label_status"]
    _, approved = post(local_ui, f"/api/agents/{created['agent_id']}/approve", {})
    assert approved["status"] == "approved"
    _, scored = post(local_ui, f"/api/agents/{created['agent_id']}/score", {"event": {
        "event_id": "workbench-taxi-new", "event_type": "taxi.half_hour",
        "event_time": "2014-11-02T12:00:00Z", "entity_ids": ["nyc-taxi"],
        "attributes": {"passengers": 0}}})
    assert scored["result"]["is_anomaly"] is True
    bundle = json.loads(get(local_ui, f"/api/agents/{created['agent_id']}/governance")[2])
    assert workbench.verify_governance_bundle(bundle)
    assert bundle["source"]["sha256"]
    with pytest.raises(ValueError, match="only binds to localhost"):
        workbench.serve("0.0.0.0", 8765)


def test_workbench_news_uses_saved_replay_and_exact_headline_feedback(local_ui, monkeypatch, tmp_path):
    history = tmp_path / "saved-news"
    event = source_event({"source_name": "ft", "title": "Nvidia AI infrastructure spending update",
                          "link": "https://example.org/story", "published_date": "2026-12-03T11:00:00Z",
                          "description": "AI infrastructure spending outlook"}, "ft")
    with closing(EventStore(history / "events.duckdb")) as ledger:
        assert ledger.add_events([event]) == 1
    monkeypatch.setattr(workbench, "WATCH_HISTORY", history)
    _, created = post(local_ui, "/api/agents", {
        "profile": "live-news", "name": "Portfolio news demo",
        "goal": "Review portfolio-relevant finance news headlines",
        "rationale": "Issuer and factor stories need a human portfolio assessment.",
        "provider": "deterministic"})
    assert created["status"] == "staged" and created["summary"]["events"] == 1
    agent_id = created["agent_id"]
    detail = json.loads(get(local_ui, f"/api/agents/{agent_id}")[2])
    assert detail["report"]["replay"]["matched"] == 1
    _, approved = post(local_ui, f"/api/agents/{agent_id}/approve", {})
    assert approved["status"] == "shadow"
    _, revision = post(local_ui, f"/api/agents/{agent_id}/feedback", {
        "event_id": event.event_id, "context": "This headline is a duplicate sector commentary.",
        "review_rate": .05})
    assert revision["feedback"]["replay"]["would_suppress_review_findings"] == 1
    _, final = post(local_ui, f"/api/agents/{agent_id}/feedback/approve", {})
    assert final["agent"]["status"] == "shadow"
    assert final["agent"]["version"] == "v2"
    assert final["feedback"]["status"] == "approved"
    _, staged_again = post(local_ui, f"/api/agents/{agent_id}/feedback", {
        "event_id": event.event_id, "context": "Keep this scoped correction for reviewer decision.",
        "review_rate": .05})
    assert staged_again["feedback"]["status"] == "proposed"
    _, rejected = post(local_ui, f"/api/agents/{agent_id}/feedback/reject", {})
    assert rejected["agent"]["version"] == "v2"
    assert rejected["agent"]["status"] == "shadow"
    assert rejected["feedback"]["status"] == "rejected"


def test_workbench_rejected_revision_restores_approved_version(local_ui):
    _, created = post(local_ui, "/api/agents", {
        "profile": "payment-exception", "goal": "Review unusually large payment exceptions",
        "rationale": "Rare high values deserve human investigation.",
        "provider": "deterministic", "review_rate": .2})
    agent_id = created["agent_id"]
    post(local_ui, f"/api/agents/{agent_id}/approve", {})
    event = {"event_id": "rollback-score", "event_type": "payment.review",
             "event_time": "2026-12-03T12:00:00Z", "entity_ids": ["acct-demo"],
             "attributes": {"amount": 420, "status": "exception"}}
    original = post(local_ui, f"/api/agents/{agent_id}/score", {"event": event})[1]["result"]
    staged = post(local_ui, f"/api/agents/{agent_id}/feedback", {
        "event_id": "payment-019", "context": "This amount came from a known scheduled settlement.",
        "review_rate": .1})[1]
    assert staged["agent"]["version"] == "v2"
    rejected = post(local_ui, f"/api/agents/{agent_id}/feedback/reject", {})[1]
    assert rejected["agent"]["version"] == "v1"
    assert rejected["agent"]["status"] == "approved"
    assert rejected["feedback"]["status"] == "rejected"
    rerun = post(local_ui, f"/api/agents/{agent_id}/score", {"event": event})[1]
    assert rerun["result"] == original and rerun["duplicate"] is True


def test_local_identity_roles_scope_agents_and_dedupe_decisions(local_ui):
    _, reviewer = post(local_ui, "/api/users", {"user_id": "alice", "role": "reviewer"})
    _, reader = post(local_ui, "/api/users", {"user_id": "bob", "role": "reader"})
    _, owned = post(local_ui, "/api/agents", {
        "profile": "payment-exception", "name": "Alice private agent",
        "goal": "Review unusually large payment exceptions",
        "rationale": "Rare values deserve a human check.", "review_rate": .2}, reviewer["token"])
    agent_id = owned["agent_id"]
    assert owned["owner_id"] == "alice"
    with pytest.raises(HTTPError) as unauthenticated:
        urlopen(local_ui + "/api/me")
    assert unauthenticated.value.code == 401
    with pytest.raises(HTTPError) as denied:
        get_as(local_ui, f"/api/agents/{agent_id}", reader["token"])
    assert denied.value.code == 403
    assert json.loads(get_as(local_ui, "/api/agents", reader["token"])[2]) == []
    assert [row["agent_id"] for row in json.loads(get_as(local_ui, "/api/agents", reviewer["token"])[2])] == [agent_id]
    with pytest.raises(HTTPError) as read_only:
        post(local_ui, "/api/agents", {"profile": "payment-exception", "goal": "Review unusually large payments",
            "rationale": "Rare values deserve a human check."}, reader["token"])
    assert read_only.value.code == 403
    post(local_ui, f"/api/agents/{agent_id}/approve", {}, reviewer["token"])
    event = {"event_id": "alice-event", "event_type": "payment.review", "event_time": "2026-12-03T12:00:00Z",
             "entity_ids": ["account"], "attributes": {"amount": 420}}
    first = post(local_ui, f"/api/agents/{agent_id}/score", {"event": event}, reviewer["token"])[1]
    second = post(local_ui, f"/api/agents/{agent_id}/score", {"event": event}, reviewer["token"])[1]
    assert first["result"] == second["result"] and second["duplicate"] is True
    with pytest.raises(HTTPError) as conflict:
        post(local_ui, f"/api/agents/{agent_id}/score", {"event": {**event, "attributes": {"amount": 1}}}, reviewer["token"])
    assert conflict.value.code == 400
    with workbench._store().connect() as db:
        audit = db.execute("SELECT actor_id,action FROM audit WHERE agent_id=? ORDER BY audit_id", (agent_id,)).fetchall()
    assert [(row["actor_id"], row["action"]) for row in audit] == [
        ("alice", "agent.create"), ("alice", "approve"), ("alice", "score"), ("alice", "score")]
    with workbench._store().connect() as db:
        stored = db.execute("SELECT token_hash FROM users WHERE user_id='alice'").fetchone()[0]
    assert stored != reviewer["token"] and len(stored) == 64


def test_two_independent_server_processes_share_scoped_durable_state(local_ui, tmp_path):
    _, created = post(local_ui, "/api/agents", {"profile": "payment-exception",
        "goal": "Review unusually large payment exceptions",
        "rationale": "Rare values deserve a human check.", "review_rate": .2})
    agent_id = created["agent_id"]
    post(local_ui, f"/api/agents/{agent_id}/approve", {})
    context = multiprocessing.get_context("spawn")
    ready, stop = context.Queue(), context.Event()
    worker = context.Process(target=_serve_shared_workbench,
                             args=(str(workbench.WORKBENCH_DIR), ready, stop))
    worker.start()
    port = ready.get(timeout=15)
    worker_url = f"http://127.0.0.1:{port}"
    try:
        event = {"event_id": "worker-process-score", "event_type": "payment.review",
                 "event_time": "2026-12-03T12:00:00Z", "entity_ids": ["shared"],
                 "attributes": {"amount": 420}}
        _, scored = post(worker_url, f"/api/agents/{agent_id}/score", {"event": event})
        assert scored["result"]["review_only"] is True
        detail = json.loads(get(local_ui, f"/api/agents/{agent_id}")[2])
        assert detail["last_score"]["event_id"] == "worker-process-score"
        assert detail["last_score"]["policy_version"] == "v1"
    finally:
        stop.set()
        worker.join(timeout=5)
        if worker.is_alive():
            worker.terminate()
            worker.join(timeout=2)
