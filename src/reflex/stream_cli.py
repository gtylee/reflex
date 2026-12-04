"""CLI for the bounded local append-only JSONL pull adapter."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import time
from typing import Any

from reflex.builder import BuilderSession
from reflex.core.models.events import NativeEvent
from reflex.core.storage import EventStore, StateStore
from reflex.runtime import ReactionRuntime
from reflex.streaming import AppendOnlyJsonlSource, IncrementalEventPull, StreamCheckpointStore, event_schema
from reflex.workbench_security import WorkbenchSecurityStore


def _runner(root: Path, agent_id: str, source_id: str):
    store = StreamCheckpointStore(root / "streams.sqlite")
    state = store.get(agent_id, source_id)
    session = BuilderSession.load_approved(state["config_path"])
    reaction = session.reaction()
    events = EventStore(state["event_ledger_path"])
    runtime_state = StateStore(state["runtime_state_path"])
    runtime = ReactionRuntime(events, runtime_state, session.function_registry())

    def process(event: NativeEvent) -> tuple[dict[str, Any], bool]:
        from reflex.core.models.events import stable_id
        run_id = stable_id("reflex-run", reaction.reaction_id, reaction.version, event.event_id, "live")
        reused = runtime_state.get("execution", "run:" + run_id) is not None
        run = runtime.process(event, reaction)
        if run.status != "succeeded":
            raise RuntimeError("approved Reaction did not finish successfully: " + "; ".join(run.errors))
        emitted = {item.event_id: item for item in events.all_events()}
        observations = [emitted[item] for item in run.emitted_event_ids if item in emitted]
        decision = observations[0].payload if observations else {"action": "record", "value": {}}
        return {"reaction_run_id": run_id, "observation_event_ids": list(run.emitted_event_ids),
                "decision": decision, "external_actions": False}, reused
    return store, session, process


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="reflex stream", description="Pull normalized append-only JSONL events into an approved local Reaction")
    p.add_argument("--workbench-dir", type=Path, default=Path(".reflex-workbench"))
    sub = p.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init", help="register a local JSONL source for an approved Builder agent")
    init.add_argument("--agent-id", required=True); init.add_argument("--source-id", required=True)
    init.add_argument("--source", type=Path, required=True)
    approve = sub.add_parser("approve-schema", help="approve the staged physical schema digest")
    approve.add_argument("--agent-id", required=True); approve.add_argument("--source-id", required=True)
    approve.add_argument("--digest", required=True); approve.add_argument("--reason", required=True)
    poll = sub.add_parser("poll", help="consume the next complete records")
    poll.add_argument("--agent-id", required=True); poll.add_argument("--source-id", required=True)
    poll.add_argument("--limit", type=int, default=100)
    status = sub.add_parser("status", help="show durable cursor and review state")
    status.add_argument("--agent-id", required=True); status.add_argument("--source-id")
    hold = sub.add_parser("hold-review", help="pause a stream for a semantic review")
    hold.add_argument("--agent-id", required=True); hold.add_argument("--source-id", required=True)
    hold.add_argument("--reason", required=True)
    clear = sub.add_parser("clear-review", help="resume after documented semantic review")
    clear.add_argument("--agent-id", required=True); clear.add_argument("--source-id", required=True)
    clear.add_argument("--reason", required=True)
    demo = sub.add_parser("demo", help="release held-back synthetic payment events in bounded batches")
    demo.add_argument("--workspace", type=Path)
    demo.add_argument("--delay", type=float, default=0)
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root = args.workbench_dir.expanduser().resolve()
    store = StreamCheckpointStore(root / "streams.sqlite")
    if args.action == "init":
        agent = WorkbenchSecurityStore(root / "workbench.sqlite").get_agent(args.agent_id)
        if not agent or agent.get("status") not in {"approved", "shadow"}:
            raise SystemExit("agent must already be approved in this Workbench")
        config = Path(agent["config_path"]).resolve(strict=True)
        session = BuilderSession.load_approved(config)
        if session.spec.domain not in {"payment-exception", "portfolio-news"}:
            raise SystemExit("stream intake currently supports approved Builder payment/news Reactions")
        source = AppendOnlyJsonlSource(args.source_id, args.source)
        with source.path.open("rb") as f:
            first = next((line for line in f if line.strip()), None)
        if first is None:
            raise SystemExit("source must contain one complete event to stage its initial schema")
        schema = event_schema(NativeEvent.model_validate_json(first))
        identity = hashlib.sha256(config.read_bytes()).hexdigest()
        paths = root / "streams" / args.agent_id / args.source_id
        record = store.register(agent_id=args.agent_id, source_id=args.source_id, source_path=str(source.path),
            config_path=str(config), sample_path=agent.get("sample_path", ""), profile=agent.get("profile", ""),
            agent_version=str(session.spec.version), config_sha256=identity,
            event_ledger_path=str(paths / "events.duckdb"), runtime_state_path=str(paths / "state.sqlite"),
            proposed_schema=schema)
        print(json.dumps({"status": record["status"], "source_id": args.source_id,
            "schema": schema, "schema_digest": record["pending_schema_sha256"],
            "next": f"reflex stream --workbench-dir {root} approve-schema --agent-id {args.agent_id} --source-id {args.source_id} --digest {record['pending_schema_sha256']} --reason 'Reviewed source field shape'"}, indent=2))
        return 0
    if args.action == "approve-schema":
        print(json.dumps(store.approve_schema(args.agent_id, args.source_id, args.digest, args.reason), indent=2)); return 0
    if args.action == "status":
        rows = store.list_agent(args.agent_id)
        if args.source_id: rows = [r for r in rows if r["source_id"] == args.source_id]
        print(json.dumps(rows, indent=2)); return 0
    if args.action == "hold-review":
        print(json.dumps(store.hold_for_review(args.agent_id, args.source_id, args.reason), indent=2)); return 0
    if args.action == "clear-review":
        print(json.dumps(store.clear_hold_after_review(args.agent_id, args.source_id, args.reason), indent=2)); return 0
    if args.action == "poll":
        state, _, process = _runner(root, args.agent_id, args.source_id)
        result = IncrementalEventPull(AppendOnlyJsonlSource(args.source_id, state.get(args.agent_id,args.source_id)["source_path"]), state, args.agent_id, process).poll(limit=args.limit)
        print(json.dumps(result, indent=2)); return 0
    if args.action == "demo":
        return demo(args.workspace, args.delay)
    return 2


def demo(workspace: Path | None = None, delay: float = 0) -> int:
    """Run an isolated deterministic train/approve, release, retry and restart demo."""
    if not 0 <= delay <= 10: raise SystemExit("delay must be between 0 and 10 seconds")
    base = workspace or Path(tempfile.mkdtemp(prefix="reflex-stream-demo-"))
    base = base.expanduser().resolve(); base.mkdir(parents=True, exist_ok=True)
    workbench = base / ".reflex-workbench"; workbench.mkdir(exist_ok=True)
    examples = Path(__file__).resolve().parents[2] / "examples/reflex-builder/conversational/payment-events.jsonl"
    training = BuilderSession(); training.load_jsonl(examples)
    training.propose(domain="payment-exception", goal="Review unusually large payment events",
        rationale="Flag rare high-value amounts for human review", source_field="amount", review_rate=.1)
    config = base / "approved-payment.json"; training.approve(config)
    approved = BuilderSession.load_approved(config)
    owner = WorkbenchSecurityStore(workbench / "workbench.sqlite")
    owner.bootstrap_admin()
    owner.save_agent("stream-demo", "admin", {"agent_id":"stream-demo", "owner_id":"admin", "status":"approved",
        "profile":"payment-exception", "config_path":str(config), "sample_path":str(examples), "version":approved.spec.version})
    stream_file = base / "incoming.jsonl"; stream_file.write_bytes(b"")
    held = []
    sample_rows = [json.loads(line) for line in examples.read_text().splitlines() if line.strip()]
    for i in range(12):
        row = dict(sample_rows[i % len(sample_rows)])
        row["event_id"] = f"stream-payment-{i+1:03}"
        row["event_time"] = f"2026-12-04T10:{i:02}:00Z"
        row["attributes"] = dict(row["attributes"]); row["attributes"]["amount"] = [45, 52, 63, 420][i % 4]
        held.append(json.dumps(row, separators=(",", ":")))
    withheld = base / "held-back.jsonl"; withheld.write_text("\n".join(held)+"\n")
    args = argparse.Namespace(agent_id="stream-demo", source_id="payment-drop", source=stream_file, workbench_dir=workbench)
    # Register the initial schema from approved training data even while source is empty.
    first_event = NativeEvent.model_validate(sample_rows[0])
    paths = workbench / "streams" / "stream-demo" / "payment-drop"
    stream_db = StreamCheckpointStore(workbench / "streams.sqlite")
    stream_db.register(agent_id="stream-demo", source_id="payment-drop", source_path=str(stream_file), config_path=str(config),
        sample_path=str(examples), profile="payment-exception", agent_version=str(approved.spec.version),
        config_sha256=hashlib.sha256(config.read_bytes()).hexdigest(), event_ledger_path=str(paths/"events.duckdb"),
        runtime_state_path=str(paths/"state.sqlite"), proposed_schema=event_schema(first_event))
    stream_db.approve_schema("stream-demo","payment-drop",stream_db.get("stream-demo","payment-drop")["pending_schema_sha256"],"Approved synthetic payment shape")
    polls=[]
    for start in range(0,12,4):
        with stream_file.open("ab") as f: f.write(("\n".join(held[start:start+4])+"\n").encode())
        st, _, proc = _runner(workbench,"stream-demo","payment-drop")
        polls.append(IncrementalEventPull(AppendOnlyJsonlSource("payment-drop",stream_file),st,"stream-demo",proc).poll())
        if delay: time.sleep(delay)
    st, _, proc = _runner(workbench,"stream-demo","payment-drop")
    retry=IncrementalEventPull(AppendOnlyJsonlSource("payment-drop",stream_file),st,"stream-demo",proc).poll()
    # An exact duplicate advances the byte cursor but creates no second finding.
    with stream_file.open("ab") as f: f.write((held[0]+"\n").encode())
    duplicate=IncrementalEventPull(AppendOnlyJsonlSource("payment-drop",stream_file),st,"stream-demo",proc).poll()
    # A previously unseen but late event is scored and counted as late.
    late_row=json.loads(held[1]); late_row["event_id"]="stream-payment-late"; late_row["event_time"]="2026-12-03T09:00:00Z"
    with stream_file.open("ab") as f: f.write((json.dumps(late_row,separators=(",",":"))+"\n").encode())
    late_result=IncrementalEventPull(AppendOnlyJsonlSource("payment-drop",stream_file),st,"stream-demo",proc).poll()
    # An incomplete final record is held until the next append completes it.
    incomplete=json.loads(held[2]); incomplete["event_id"]="stream-payment-tail"
    tail=json.dumps(incomplete,separators=(",",":"))
    with stream_file.open("ab") as f: f.write(tail[:20].encode())
    tail_pending=IncrementalEventPull(AppendOnlyJsonlSource("payment-drop",stream_file),st,"stream-demo",proc).poll()
    with stream_file.open("ab") as f: f.write(tail[20:].encode()+b"\n")
    tail_done=IncrementalEventPull(AppendOnlyJsonlSource("payment-drop",stream_file),st,"stream-demo",proc).poll()
    # Material physical schema drift pauses before scoring or advancing the cursor.
    changed=json.loads(held[3]); changed["event_id"]="stream-payment-schema-change"; changed["attributes"]["currency"]="GBP"
    with stream_file.open("ab") as f: f.write((json.dumps(changed,separators=(",",":"))+"\n").encode())
    schema_pause=IncrementalEventPull(AppendOnlyJsonlSource("payment-drop",stream_file),st,"stream-demo",proc).poll()
    final=st.get("stream-demo","payment-drop")
    # Independent batch baseline uses the same approved package without stream state.
    baseline={}
    for raw in [*held, json.dumps(late_row), tail]:
        row=json.loads(raw); baseline[row["event_id"]]=approved.score_new(row)
    actual_store=EventStore(final["event_ledger_path"])
    actual_events=actual_store.all_events()
    actual={}
    for observation in actual_events:
        if getattr(observation,"event_kind",None)=="observation" and observation.parent_event_ids:
            actual[observation.parent_event_ids[0]]=observation.payload.get("value")
    baseline_match=len(baseline)==len(actual) and all(
        json.loads(json.dumps(actual.get(event_id), sort_keys=True, default=list)) ==
        json.loads(json.dumps(expected, sort_keys=True, default=list))
        for event_id,expected in baseline.items())
    actual_store.close()
    report={"result":"ok", "approved_reaction":"payment-exception@1", "released_batches":polls,
        "unchanged_retry":retry, "duplicate_retry":duplicate,"late_event":late_result,
        "incomplete_record_pending":tail_pending,"incomplete_record_completed":tail_done,
        "schema_change_pause":schema_pause,"batch_baseline_matches":baseline_match,
        "final_status":final,"unique_events":final["processed_count"],
        "model_calls_at_runtime":0,"external_actions":False,"held_back_input":str(withheld),"workspace":str(base)}
    out=base/"demo-report.json"; out.write_text(json.dumps(report,indent=2,default=str)+"\n")
    print(json.dumps({"workspace":str(base),"batches":[{"processed":p["processed"],"cursor_line":p["cursor_line"]} for p in polls],
        "retry_processed":retry["processed"],"unique_events":final["processed_count"],"duplicates":final["duplicate_count"],
        "pending_schema_review":final["status"],"baseline_matches":baseline_match,
        "runtime_llm_calls":0,"report":str(out)},indent=2))
    return 0


if __name__ == "__main__": raise SystemExit(main())
