"""A localhost-only UI for creating and reviewing REFLEX agents.

This module is intentionally an application shell over the existing Builder,
dataset adapters, and finance-news lifecycle. It registers no new executable
functions and provides no external action path.
"""

from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import shutil
from pathlib import Path
import threading
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from .builder import BuilderSession, DeterministicChat
from .builder_datasets import DatasetBuilderSession
from .chat_providers import CodexCliChat, CodexProviderError
from .core.storage import EventStore
from .news_watch import lifecycle as news_lifecycle
from .news_watch.lens import Portfolio, news_functions
from .workbench_security import WorkbenchSecurityStore

ROOT = Path(__file__).resolve().parents[2]
WORKBENCH_DIR = Path(os.getenv("REFLEX_WORKBENCH_DIR", str(ROOT / ".reflex-workbench")))
SAMPLE_DIR = ROOT / "examples" / "reflex-builder" / "conversational"
PORTFOLIO_PATH = ROOT / "examples" / "news-watch" / "portfolio.json"
WATCH_HISTORY = ROOT / ".reflex-news-watch"
NEWS_MCP = ROOT / ".reflex-news-mcp"
TAXI_SOURCE = ROOT / ".reflex-nab" / "source" / "data" / "realKnownCause" / "nyc_taxi.csv"

_LOCK = threading.RLock()
_AGENTS: dict[str, dict[str, Any]] = {}
_SESSIONS: dict[str, Any] = {}
_AGENT_CHATS: dict[str, Any] = {}
_STORES: dict[str, WorkbenchSecurityStore] = {}
_REQUEST = threading.local()


def _store() -> WorkbenchSecurityStore:
    path = str((WORKBENCH_DIR / "workbench.sqlite").resolve())
    if path not in _STORES:
        _STORES[path] = WorkbenchSecurityStore(path)
    return _STORES[path]


def _current_user() -> dict[str, str]:
    return getattr(_REQUEST, "user", {"user_id": "admin", "role": "admin"})


def _authorize_agent(agent_id: str) -> dict[str, Any]:
    record = _restore_agent(agent_id)
    user = _current_user()
    if user["role"] != "admin" and record.get("owner_id", "admin") != user["user_id"]:
        raise PermissionError("agent is outside this user's scope")
    return record


class WorkbenchDeterministicChat(DeterministicChat):
    """A visible test double whose calls can be counted in saved metadata."""

    def __init__(self):
        self.calls = 0

    def reply(self, messages):
        self.calls += 1
        if "summarize this reviewer correction" in messages[-1]["content"].casefold():
            return "Deterministic summary; original reviewer context is retained verbatim."
        return super().reply(messages)

    def provider_metadata(self):
        return {"provider": "deterministic-test-double", "model": None,
                "calls_used": self.calls, "calls_succeeded": self.calls,
                "total_tokens": None}


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, Path):
        return str(value)
    raise TypeError(type(value).__name__)


def _agent_dir(agent_id: str) -> Path:
    if not agent_id.startswith("agent-") or not agent_id[6:].isalnum():
        raise ValueError("invalid agent ID")
    return WORKBENCH_DIR / "agents" / agent_id


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _load_approved_session(record: dict[str, Any]):
    """Rehydrate both the approved package and its local replay evidence."""
    config_path = record["config_path"]
    if record["profile"] in {"payment-exception", "portfolio-news"}:
        session = BuilderSession.load_approved(config_path)
        session.events = _read_events(Path(record["sample_path"]))
        return session
    session = DatasetBuilderSession.load_approved(config_path, DeterministicChat())
    if record.get("sample_path") and Path(record["sample_path"]).exists():
        restored = DatasetBuilderSession.load(session.dataset, record["sample_path"], DeterministicChat())
        session.rows, session.train_rows, session.holdout_rows = restored.rows, restored.train_rows, restored.holdout_rows
    return session


def _versioned_config_path(agent_id: str, session: Any) -> Path:
    version = session.spec.version if isinstance(session, BuilderSession) else session.version
    return _agent_dir(agent_id) / f"approved.v{version}.json"


def _save_agent(record: dict[str, Any]) -> None:
    folder = _agent_dir(record["agent_id"])
    folder.mkdir(parents=True, exist_ok=True)
    clean = {k: v for k, v in record.items() if k != "session"}
    owner_id = clean.setdefault("owner_id", "admin")
    report = clean.pop("report", None)
    _store().save_agent(record["agent_id"], owner_id, clean, report)
    (folder / "agent.json").write_text(json.dumps(clean, indent=2, default=_jsonable) + "\n")
    if record.get("report") is not None:
        (folder / "report.json").write_text(json.dumps(record["report"], indent=2, default=str) + "\n")


def _restore_agent(agent_id: str) -> dict[str, Any]:
    with _LOCK:
        if agent_id in _AGENTS:
            return _AGENTS[agent_id]
    folder = _agent_dir(agent_id)
    path = folder / "agent.json"
    record = _store().get_agent(agent_id)
    if record is None:
        if not path.is_file():
            raise ValueError("agent was not found")
        record = json.loads(path.read_text())
        record.setdefault("owner_id", "admin")
        _store().save_agent(agent_id, record["owner_id"], record)
    report_path = folder / "report.json"
    if "report" not in record and report_path.is_file():
        record["report"] = json.loads(report_path.read_text())
    # Approved profiles can be safely reconstructed from their typed saved config.
    if record.get("status") == "staged revision":
        record["session"] = _restore_session(record)
    elif record.get("config_path") and Path(record["config_path"]).is_file():
        if record["profile"] in {"payment-exception", "portfolio-news", "nyc-taxi"}:
            record["session"] = _load_approved_session(record)
    elif record.get("profile") != "live-news":
        record["session"] = _restore_session(record)
    with _LOCK:
        _AGENTS[agent_id] = record
    return record


def _list_agents(user: dict[str, str] | None = None) -> list[dict[str, Any]]:
    folder = WORKBENCH_DIR / "agents"
    rows = _store().list_agents(user or {"user_id": "admin", "role": "admin"})
    known = {row.get("agent_id") for row in rows}
    if folder.is_dir():
        for path in sorted(folder.glob("agent-*/agent.json"), key=lambda item: item.stat().st_mtime, reverse=True):
            try:
                legacy = json.loads(path.read_text())
                if legacy.get("agent_id") not in known:
                    legacy.setdefault("owner_id", "admin")
                    _store().save_agent(legacy["agent_id"], legacy["owner_id"], legacy)
                    if (user or {"role": "admin"})["role"] == "admin":
                        rows.append(legacy)
            except (OSError, json.JSONDecodeError):
                continue
    return rows


def _profiles() -> list[dict[str, Any]]:
    return [
        {"id": "live-news", "name": "Portfolio news", "kind": "News watcher",
         "available": PORTFOLIO_PATH.is_file(), "source": str(PORTFOLIO_PATH.relative_to(ROOT)),
         "note": "Uses the saved local finance-news ledger and the registered portfolio lens."},
        {"id": "payment-exception", "name": "Payment exceptions", "kind": "Synthetic Builder demo",
         "available": (SAMPLE_DIR / "payment-events.jsonl").is_file(),
         "source": "examples/reflex-builder/conversational/payment-events.jsonl",
         "note": "Synthetic events; review scores are illustrative."},
        {"id": "portfolio-news", "name": "Portfolio news sample", "kind": "Synthetic Builder demo",
         "available": (SAMPLE_DIR / "news-events.jsonl").is_file(),
         "source": "examples/reflex-builder/conversational/news-events.jsonl",
         "note": "Synthetic story events; separate from live publisher feeds."},
        {"id": "nyc-taxi", "name": "NYC taxi anomalies", "kind": "NAB anomaly profile",
         "available": TAXI_SOURCE.is_file(),
         "source": str(TAXI_SOURCE.relative_to(ROOT)) if TAXI_SOURCE.is_relative_to(ROOT) else "local NAB source",
         "note": "Uses the existing temporal NAB adapter. NAB anomaly windows are not point labels."},
    ]


def _provider_reply(provider: str, goal: str, profile: str, *, news: bool = False):
    if provider == "codex":
        model = CodexCliChat(max_calls=2)
        if news:
            allowed = news_functions()[0].ref.ref
            class NewsChat:
                def reply(self, _messages):
                    prompt = ("Return JSON fields function_ref, summary, review_only. "
                              "Only use this registered function; do not create code or actions. "
                              f"Use review_only true. Function: {allowed}. Goal: {goal}")
                    return model.reply([{"role": "user", "content": prompt}])
            return NewsChat(), model
        response = model.reply([{"role": "user", "content":
            "Respond in one sentence describing how this goal maps to the fixed, review-only "
            f"REFLEX profile {profile}. If essential information is missing, ask one short question. "
            f"Do not write rules, code, or actions. Goal: {goal}"}])
        return WorkbenchDeterministicChat(), model, response
    if news:
        allowed = news_functions()[0].ref.ref
        class FixedNewsChat:
            def reply(self, messages):
                prompt = messages[-1]["content"]
                if "Evidence headline:" in prompt:
                    headline = prompt.split("Evidence headline:", 1)[1].split("\nReviewer context:", 1)[0].strip()
                    return json.dumps({"condition": "exact_headline", "exact_headline": headline,
                                       "decision": "suppress_review",
                                       "summary": "Exact-headline correction staged for human review."})
                if "function_ref" not in prompt or "review_only" not in prompt:
                    return "This profile maps saved finance stories to the configured portfolio using its registered review lens. The conversation cannot change that lens; use a staged correction to revise a specific evidenced story."
                return json.dumps({"function_ref": allowed,
                                   "summary": "Maps the goal to the registered portfolio-news review lens.",
                                   "review_only": True})
        return FixedNewsChat(), None
    return WorkbenchDeterministicChat(), None, "Deterministic fixed-profile workflow; no LLM call was made."


def _merge_provider_usage(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """Keep provider call/token totals monotonic across process restarts."""
    merged = {**current, "max_calls": previous.get("max_calls", current.get("max_calls", 2))}
    for key in ("calls_used", "calls_succeeded"):
        merged[key] = int(previous.get(key, 0)) + int(current.get(key, 0))
    old_tokens, new_tokens = previous.get("total_tokens") or {}, current.get("total_tokens") or {}
    totals = {key: int(old_tokens.get(key, 0)) + int(new_tokens.get(key, 0))
              for key in set(old_tokens) | set(new_tokens)}
    merged["total_tokens"] = totals or None
    merged["calls"] = [*previous.get("calls", []), *current.get("calls", [])]
    return merged


def _remaining_codex_chat(record: dict[str, Any]) -> CodexCliChat:
    metadata = record.get("provider_metadata") or {}
    limit = int(metadata.get("max_calls", 2))
    used = int(metadata.get("calls_used", 0))
    if used >= limit:
        raise ValueError("this agent has used its bounded Codex conversation budget")
    return CodexCliChat(max_calls=limit - used)


def _read_events(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _seed_news_history(out: Path) -> int:
    source = WATCH_HISTORY / "events.duckdb"
    if not source.is_file():
        return 0
    with closing(EventStore(source)) as original:
        events = original.native_events()
    with closing(EventStore(out / "events.duckdb")) as target:
        return target.add_events(events)


def _create_agent(payload: dict[str, Any]) -> dict[str, Any]:
    profile = payload.get("profile")
    if profile not in {row["id"] for row in _profiles() if row["available"]}:
        raise ValueError("choose an available registered profile")
    goal = str(payload.get("goal", "")).strip()
    rationale = str(payload.get("rationale", "")).strip()
    if len(goal) < 8 or len(rationale) < 8:
        raise ValueError("enter a review goal and why it matters (at least 8 characters each)")
    provider = payload.get("provider", "deterministic")
    if provider not in {"deterministic", "codex"}:
        raise ValueError("provider must be deterministic or codex")
    agent_id = "agent-" + uuid4().hex[:12]
    folder = _agent_dir(agent_id)
    folder.mkdir(parents=True, exist_ok=False)
    now = datetime.now(timezone.utc).isoformat()

    if profile == "live-news":
        portfolio = Portfolio.model_validate_json(PORTFOLIO_PATH.read_text())
        out = folder / "news"
        _seed_news_history(out)
        if provider == "codex":
            chat, model = _provider_reply(provider, goal, profile, news=True)
        else:
            chat, model = _provider_reply(provider, goal, profile, news=True)
        staged = news_lifecycle.propose(portfolio, out, goal, provider=provider, chat=chat)
        preview = news_lifecycle.preview(portfolio, out, staged["candidate_id"])
        report = {"kind": "news", "profile": profile, "candidate": staged,
                  "replay": preview, "source_events": preview["events_replayed"],
                  "limitations": preview["limitation"]}
        record = {"agent_id": agent_id, "name": str(payload.get("name") or goal[:42]).strip(),
                  "profile": profile, "status": "staged", "version": staged["version"],
                  "goal": goal, "rationale": rationale, "provider": provider,
                  "provider_metadata": model.provider_metadata() if model else {"provider": "deterministic-test-double", "calls_used": 0},
                  "source": _display_path(out / "events.duckdb"),
                  "out_dir": str(out), "portfolio_path": str(PORTFOLIO_PATH),
                  "candidate_id": staged["candidate_id"], "created_at": now,
                  "report": report, "session": None, "conversation": []}
        _AGENT_CHATS[agent_id] = model or chat
    elif profile in {"payment-exception", "portfolio-news"}:
        sample = SAMPLE_DIR / ("payment-events.jsonl" if profile == "payment-exception" else "news-events.jsonl")
        if provider == "codex":
            chat, model, conversation = _provider_reply(provider, goal, profile)
        else:
            chat, model, conversation = _provider_reply(provider, goal, profile)
        session = BuilderSession(model=model or chat)
        session.messages = [{"role": "user", "content": goal},
                            {"role": "assistant", "content": conversation}]
        _AGENT_CHATS[agent_id] = session.model
        session.load_jsonl(sample)
        domain = profile
        field = "amount" if domain == "payment-exception" else "portfolio_overlap"
        spec = session.propose(domain=domain, goal=goal, rationale=rationale, source_field=field,
                               review_rate=float(payload.get("review_rate", .1)))
        report = {"kind": "builder", "conversation": conversation,
                  "proposal": spec.model_dump(mode="json"), "replay": session.replay,
                  "source_rows": len(session.events),
                  "provider_metadata": model.provider_metadata() if model else {"provider": "deterministic", "calls_used": 0},
                  "limitation": session.replay["warning"]}
        record = {"agent_id": agent_id, "name": str(payload.get("name") or goal[:42]).strip(),
                  "profile": profile, "status": "staged", "version": f"v{spec.version}",
                  "goal": goal, "rationale": rationale, "provider": provider,
                  "provider_metadata": report["provider_metadata"], "source": _display_path(sample),
                  "sample_path": str(sample), "config_path": None, "created_at": now,
                  "report": report, "session": session}
    else:
        source = TAXI_SOURCE
        if provider == "codex":
            chat, model, conversation = _provider_reply(provider, goal, profile)
        else:
            chat, model, conversation = _provider_reply(provider, goal, profile)
        session = DatasetBuilderSession.load("nyc-taxi", source, chat)
        session.model = model or chat
        report = session.propose(goal=goal, rationale=rationale,
                                 review_rate=float(payload.get("review_rate", .01)))
        report["conversation"] = conversation
        record = {"agent_id": agent_id, "name": str(payload.get("name") or goal[:42]).strip(),
                  "profile": profile, "status": "staged", "version": f"v{report['version']}",
                  "goal": goal, "rationale": rationale, "provider": provider,
                  "provider_metadata": model.provider_metadata() if model else {"provider": "deterministic", "calls_used": 0},
                  "source": _display_path(source), "sample_path": str(source),
                  "config_path": None, "created_at": now, "report": report, "session": session,
                  "conversation": []}
        _AGENT_CHATS[agent_id] = session.model
    with _LOCK:
        _AGENTS[agent_id] = record
        if record.get("session") is not None:
            _SESSIONS[agent_id] = record["session"]
    record["owner_id"] = _current_user()["user_id"]
    _save_agent(record)
    return _agent_view(record)


def _report_summary(record: dict[str, Any]) -> dict[str, Any]:
    report = record.get("report") or {}
    if report.get("kind") == "news":
        replay = report.get("replay", {})
        return {"events": replay.get("events_replayed", 0), "matches": replay.get("matched", 0),
                "alerts": replay.get("review_findings", 0), "examples": replay.get("examples", []),
                "limitation": report.get("limitations"), "calibration": None}
    if record.get("profile") == "nyc-taxi":
        replay = report
        return {"events": replay.get("split_counts", {}).get("holdout", 0),
                "matches": replay.get("holdout_alerts", 0), "alerts": replay.get("review_workload", {}).get("review_cases", 0),
                "examples": [x for x in (replay.get("examples", {}).get("flagged"), replay.get("examples", {}).get("unflagged")) if x],
                "limitation": replay.get("label_status"),
                "calibration": {"threshold": replay.get("threshold"), "review_rate": replay.get("review_rate"),
                                "split_counts": replay.get("split_counts"),
                                "calibration_alerts": replay.get("calibration_alerts")}}
    replay = report.get("replay", {})
    return {"events": replay.get("event_count", 0), "matches": replay.get("alert_count", 0),
            "alerts": replay.get("alert_count", 0), "examples": replay.get("examples", []),
            "limitation": replay.get("warning"), "calibration": replay.get("calibration")}


def _agent_view(record: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in {"agent_id": record["agent_id"], "name": record["name"],
            "profile": record["profile"], "status": record["status"], "version": record["version"],
            "goal": record["goal"], "rationale": record["rationale"], "provider": record["provider"],
            "owner_id": record.get("owner_id", "admin"),
            "provider_metadata": record.get("provider_metadata"), "source": record["source"],
            "created_at": record["created_at"], "summary": _report_summary(record),
            "candidate_id": record.get("candidate_id"), "limitations": record.get("limitations")}.items() if v is not None}


def _approve(agent_id: str) -> dict[str, Any]:
    record = _restore_agent(agent_id)
    if record["status"] != "staged":
        raise ValueError("only a staged agent can be approved")
    if record["profile"] == "live-news":
        result = news_lifecycle.approve(Portfolio.model_validate_json(PORTFOLIO_PATH.read_text()),
                                        Path(record["out_dir"]), record["candidate_id"])
        record["approved_at"] = datetime.now(timezone.utc).isoformat()
        record["version"] = result["version"]
        record["status"] = "shadow"
    else:
        session = record.get("session") or _restore_session(record)
        config_path = _versioned_config_path(agent_id, session)
        saved = session.approve(config_path)
        record["session"] = session
        record["config_path"] = str(saved)
        record["status"] = "approved"
        record["approved_at"] = datetime.now(timezone.utc).isoformat()
        record["approved_report"] = deepcopy(record.get("report"))
        record["version"] = f"v{session.spec.version}" if isinstance(session, BuilderSession) else f"v{session.version}"
    _save_agent(record)
    return _agent_view(record)


def _restore_session(record: dict[str, Any]):
    if record.get("status") == "staged revision" and record.get("profile") in {"payment-exception", "portfolio-news"}:
        proposal = record.get("report", {}).get("proposal", {})
        session = BuilderSession(model=DeterministicChat())
        session.load_jsonl(record["sample_path"])
        session.propose(domain=record["profile"], goal=proposal.get("goal", record["goal"]),
                        rationale=proposal.get("rationale", record["rationale"]),
                        source_field=proposal.get("source_field", "amount" if record["profile"] == "payment-exception" else "portfolio_overlap"),
                        review_rate=float(proposal.get("review_rate", .1)))
        target_version = int(proposal.get("version", session.spec.version))
        while session.spec.version < target_version:
            session.refine(goal=proposal.get("goal", record["goal"]),
                           rationale=proposal.get("rationale", record["rationale"]),
                           review_rate=float(proposal.get("review_rate", .1)))
        return session
    if record.get("config_path") and Path(record["config_path"]).is_file():
        return _load_approved_session(record)
    if record["profile"] in {"payment-exception", "portfolio-news"}:
        session = BuilderSession(model=DeterministicChat())
        session.load_jsonl(record["sample_path"])
        field = "amount" if record["profile"] == "payment-exception" else "portfolio_overlap"
        spec = record.get("report", {}).get("proposal", {})
        session.propose(domain=record["profile"], goal=spec.get("goal", record["goal"]),
                        rationale=spec.get("rationale", record["rationale"]),
                        source_field=field, review_rate=float(spec.get("review_rate", .1)))
        if record.get("status") == "staged revision" and int(record.get("version", "v1")[1:]) > 1:
            session.refine(goal=spec.get("goal", record["goal"]), rationale=spec.get("rationale", record["rationale"]),
                           review_rate=float(spec.get("review_rate", .1)))
        return session
    session = DatasetBuilderSession.load("nyc-taxi", record["sample_path"], DeterministicChat())
    report = record.get("report", {})
    session.propose(goal=report.get("goal", record["goal"]), rationale=report.get("rationale", record["rationale"]),
                    review_rate=float(report.get("review_rate", .01)))
    feedback = record.get("feedback")
    if feedback and feedback.get("status") == "replayed_pending_approval":
        revision = report.get("revision_candidate", {})
        session.refine(review_rate=float(report.get("review_rate", .01)),
                       reviewer_context=revision.get("context", feedback.get("context", "Reviewer context")),
                       event_ids=tuple(revision.get("event_ids", [feedback["event_id"]])),
                       evidence_refs=tuple(revision.get("evidence_refs", feedback.get("evidence_ids", []))),
                       scope=revision.get("scope", feedback.get("scope", "selected source evidence")),
                       valid_until=revision.get("valid_until"))
    return session


def _score(agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    record = _restore_agent(agent_id)
    if record["status"] not in {"approved", "shadow"}:
        raise ValueError("approve the staged agent before running it")
    if record["profile"] == "live-news":
        if not NEWS_MCP.is_dir():
            raise ValueError("finance-news MCP is not installed; see the News Watch guide")
        result = news_lifecycle.poll(Portfolio.model_validate_json(PORTFOLIO_PATH.read_text()),
                                     Path(record["out_dir"]), record["candidate_id"], NEWS_MCP,
                                     [str(payload.get("source") or "ft")],
                                     limit=min(max(int(payload.get("limit", 2)), 1), 5))
        queue = _news_queue(Path(record["out_dir"]))
        record["last_run"] = {**result, "review_queue": queue}
        record["last_run_at"] = datetime.now(timezone.utc).isoformat()
        record["status"] = "shadow"
        _save_agent(record)
        return {"agent": _agent_view(record), "run": result,
                "review_queue": queue}
    session = record.get("session") or _restore_session(record)
    event = payload.get("event")
    if not isinstance(event, dict):
        raise ValueError("provide one new event object")
    event_id = str(event.get("event_id", "")).strip()
    if not event_id:
        raise ValueError("new event requires an event_id")
    decision_key = f"{event_id}@{record['version']}"
    payload_hash = _canonical_digest(event)
    previous = _store().get_decision(agent_id, decision_key, payload_hash)
    if previous is not None:
        record["last_score"] = previous
        _save_agent(record)
        return {"agent": _agent_view(record), "result": previous, "duplicate": True}
    if record["profile"] == "nyc-taxi":
        result = session.score_new(session.feature_row_for_event(event))
        result = dict(result)
        result["event_id"] = event.get("event_id")
        result["event_time"] = event.get("event_time")
        result["evidence_ids"] = list(event.get("evidence_ids", [event.get("event_id")]))
    else:
        result = session.score_new(event)
    result = dict(result)
    result.setdefault("event_id", event_id)
    result["policy_version"] = record["version"]
    actor = _current_user()["user_id"]
    result, _created = _store().score_once(agent_id, decision_key, payload_hash, result, actor)
    record["last_score"] = result
    record["last_score_at"] = datetime.now(timezone.utc).isoformat()
    _save_agent(record)
    return {"agent": _agent_view(record), "result": result}


def _news_queue(out: Path) -> list[dict[str, Any]]:
    ledger_path = out / "events.duckdb"
    if not ledger_path.is_file():
        return []
    with closing(EventStore(ledger_path)) as ledger:
        events = ledger.events()
    native = {event.event_id: event for event in events if event.event_kind == "native"}
    findings = {}
    for event in events:
        if event.event_kind == "observation" and event.event_type == "observation.portfolio_news_review":
            parent = event.parent_event_ids[0] if event.parent_event_ids else ""
            if parent in native:
                findings[parent] = event
    result = []
    for parent, finding in findings.items():
        source = native[parent]
        result.append({"event_id": parent, "headline": source.payload["headline"],
                       "url": source.provenance.get("source_url"), "review": finding.payload.get("review"),
                       "category": finding.payload.get("category"), "priority": finding.payload.get("priority"),
                       "positions": finding.payload.get("positions", []),
                       "feedback_id": finding.payload.get("reviewer_feedback_id")})
    return sorted(result, key=lambda item: (-int(item.get("priority", 0)), item["headline"]))[:40]


def _feedback(agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    record = _restore_agent(agent_id)
    context = str(payload.get("context", "")).strip()
    event_id = str(payload.get("event_id", "")).strip()
    if len(context) < 8 or not event_id:
        raise ValueError("select evidence and enter reviewer context")
    if record["profile"] == "live-news":
        chat = _AGENT_CHATS.get(agent_id)
        if chat is None:
            if record["provider"] == "codex":
                chat = _remaining_codex_chat(record)
            else:
                chat, _model = _provider_reply("deterministic", record["goal"], record["profile"], news=True)
            _AGENT_CHATS[agent_id] = chat
        candidate = news_lifecycle.propose_correction(Path(record["out_dir"]), record["candidate_id"],
                                                       event_id, context, provider=record["provider"],
                                                       chat=chat)
        replay = news_lifecycle.correction_replay(
            Portfolio.model_validate_json(PORTFOLIO_PATH.read_text()), Path(record["out_dir"]), candidate["feedback_id"])
        record["feedback"] = replay
        record["feedback"]["recorded_at"] = datetime.now(timezone.utc).isoformat()
        if candidate.get("provider_metadata"):
            record["provider_metadata"] = _merge_provider_usage(record.get("provider_metadata", {}), candidate["provider_metadata"])
    else:
        session = record.get("session") or _restore_session(record)
        source_rows = session.events if isinstance(session, BuilderSession) else session.rows
        evidence = None
        if isinstance(session, BuilderSession):
            evidence = next((row.get("event_id") for row in source_rows if row.get("event_id") == event_id), None)
            if evidence is None:
                raise ValueError("the selected event is not in the source sample")
            report = record["report"]
            old_alerts = report["replay"]["alert_count"]
            revised_rate = float(payload.get("review_rate", session.spec.review_rate * .5))
            session.refine(rationale=(record["rationale"] + " Reviewer context: " + context)[:500],
                           review_rate=revised_rate)
            new_alerts = session.replay["alert_count"]
            feedback = {"status": "replayed_pending_approval", "event_id": event_id,
                        "evidence_id": evidence, "context": context,
                        "scope": "training and calibration policy; source sample only",
                        "before_alerts": old_alerts, "after_alerts": new_alerts,
                        "note": "Context is retained as reviewer knowledge; it is not used as a training label."}
            record["report"] = {"kind": "builder", "proposal": session.spec.model_dump(mode="json"),
                                "replay": session.replay, "source_rows": len(session.events),
                                "provider_metadata": record["provider_metadata"], "limitation": session.replay["warning"]}
        else:
            known = {p[0].subject: p for p in source_rows}
            if event_id not in known and event_id not in {ref for p in source_rows for ref in p[3]}:
                raise ValueError("the selected event/evidence is not in the source sample")
            report = record["report"]
            old_alerts = report["holdout_alerts"]
            selected = known.get(event_id)
            evidences = list(selected[3]) if selected else [event_id]
            if record["provider"] == "codex":
                session.model = _AGENT_CHATS.get(agent_id) or _remaining_codex_chat(record)
            elif not hasattr(session.model, "provider_metadata"):
                session.model = WorkbenchDeterministicChat()
            session.refine(review_rate=float(payload.get("review_rate", session.review_rate * .5)),
                           reviewer_context=context, event_ids=(event_id,), evidence_refs=tuple(evidences),
                           scope="selected source evidence; no evaluator labels", valid_until=None)
            report = session.report
            record["rationale"] = session.rationale
            if hasattr(session.model, "provider_metadata"):
                current_usage = session.model.provider_metadata()
                record["provider_metadata"] = (_merge_provider_usage(record.get("provider_metadata", {}), current_usage)
                                                if record["provider"] == "codex" else current_usage)
            feedback = {"status": "replayed_pending_approval", "event_id": event_id,
                        "evidence_ids": evidences, "context": context,
                        "scope": "source rows and training-only fit; no evaluator labels",
                        "before_alerts": old_alerts, "after_alerts": report["holdout_alerts"],
                        "note": "Reviewer context is linked as provenance; holdout labels remain unavailable."}
            record["report"] = report
        record["feedback"] = feedback
        record["feedback"]["recorded_at"] = datetime.now(timezone.utc).isoformat()
        record["session"] = session
        record["status"] = "staged revision"
        record["version"] = f"v{session.spec.version}" if isinstance(session, BuilderSession) else f"v{session.version}"
        _SESSIONS[agent_id] = session
    _save_agent(record)
    return {"agent": _agent_view(record), "feedback": record["feedback"]}


def _approve_feedback(agent_id: str) -> dict[str, Any]:
    record = _restore_agent(agent_id)
    candidate = record.get("feedback")
    if not candidate or candidate.get("status") != "replayed_pending_approval":
        if record.get("profile") == "live-news" and candidate and candidate.get("status") == "proposed":
            result = news_lifecycle.approve_correction(
                Portfolio.model_validate_json(PORTFOLIO_PATH.read_text()), Path(record["out_dir"]), candidate["feedback_id"])
            record["feedback"] = result
            record["version"] = news_lifecycle.get_reaction(Path(record["out_dir"]), record["candidate_id"])["version"]
            record["approved_at"] = datetime.now(timezone.utc).isoformat()
            _save_agent(record)
            return {"agent": _agent_view(record), "feedback": result}
        raise ValueError("replay a reviewer correction before approving it")
    session = record.get("session") or _restore_session(record)
    config_path = _versioned_config_path(agent_id, session)
    session.approve(config_path)
    record["session"] = session
    record["config_path"] = str(config_path)
    record["status"] = "approved"
    record["approved_at"] = datetime.now(timezone.utc).isoformat()
    record["approved_report"] = deepcopy(record.get("report"))
    record["version"] = f"v{session.spec.version}" if isinstance(session, BuilderSession) else f"v{session.version}"
    candidate["status"] = "approved"
    candidate["approved_at"] = datetime.now(timezone.utc).isoformat()
    record["feedback"] = candidate
    _save_agent(record)
    return {"agent": _agent_view(record), "feedback": candidate}


def _reject_feedback(agent_id: str) -> dict[str, Any]:
    """Discard a staged revision and restore the last approved local snapshot."""
    record = _restore_agent(agent_id)
    candidate = record.get("feedback")
    if not candidate:
        raise ValueError("there is no reviewer revision to reject")
    if record["profile"] == "live-news":
        candidate = news_lifecycle.reject_correction(Path(record["out_dir"]), candidate["feedback_id"])
        record["status"] = "shadow"
    else:
        if candidate.get("status") != "replayed_pending_approval":
            raise ValueError("only a replayed, unapproved revision can be rejected")
        candidate["status"] = "rejected"
        candidate["rejected_at"] = datetime.now(timezone.utc).isoformat()
        session = _restore_session({**record, "status": "approved"})
        record["session"] = session
        record["status"] = "approved"
        record["version"] = f"v{session.spec.version}" if isinstance(session, BuilderSession) else f"v{session.version}"
        record["report"] = deepcopy(record.get("approved_report"))
        _SESSIONS[agent_id] = session
    record["feedback"] = candidate
    _save_agent(record)
    return {"agent": _agent_view(record), "feedback": candidate}


def _agent_detail(agent_id: str) -> dict[str, Any]:
    record = _restore_agent(agent_id)
    report = record.get("report")
    if report and record.get("profile") == "nyc-taxi":
        report = deepcopy({key: value for key, value in report.items() if key != "holdout_predictions"})
        workload = report.get("review_workload", {})
        if isinstance(workload.get("cases"), list):
            workload["cases"] = workload["cases"][:30]
    return {"agent": _agent_view(record), "report": report,
            "feedback": record.get("feedback"), "last_run": record.get("last_run"),
            "last_score": record.get("last_score"), "conversation": record.get("conversation", []),
            "profile": next((p for p in _profiles() if p["id"] == record["profile"]), {})}


def _canonical_digest(value: Any) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def governance_bundle(agent_id: str) -> dict[str, Any]:
    """Build a self-contained, content-addressed governance record for one agent."""
    record = _restore_agent(agent_id)
    report = record.get("report") or {}
    source_path = Path(record.get("sample_path") or record.get("source", ""))
    if record.get("profile") == "live-news":
        source_path = Path(record["out_dir"]) / "events.duckdb"
    source_digest = sha256(source_path.read_bytes()).hexdigest() if source_path.is_file() else None
    config_path = Path(record["config_path"]) if record.get("config_path") else None
    config_digest = sha256(config_path.read_bytes()).hexdigest() if config_path and config_path.is_file() else None
    candidate = report.get("candidate") if isinstance(report.get("candidate"), dict) else {}
    reaction = candidate.get("reaction") or report.get("proposal") or {}
    safe_report = deepcopy(report)
    if record.get("profile") == "nyc-taxi":
        safe_report.pop("holdout_predictions", None)
    source_ids: set[str] = set()
    def collect_ids(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"event_id", "evidence_id"} and isinstance(item, str):
                    source_ids.add(item)
                collect_ids(item)
        elif isinstance(value, (tuple, list)):
            for item in value:
                collect_ids(item)
    collect_ids(safe_report)
    collect_ids(record.get("feedback"))
    collect_ids(record.get("last_score"))
    provider_metadata = record.get("provider_metadata") or {}
    payload = {
        "schema": "reflex.governance-bundle.v1",
        "agent": {key: record.get(key) for key in ("agent_id", "name", "profile", "goal", "rationale", "source", "status", "version", "provider", "created_at", "approved_at", "last_score_at", "last_run_at")},
        "source": {"path": record.get("source"), "sha256": source_digest, "event_ids": sorted(source_ids)},
        "reaction": {"definition": reaction, "sha256": _canonical_digest(reaction) if reaction else None},
        "policy": {"config_path": _display_path(config_path) if config_path else None, "sha256": config_digest},
        "provider": {"metadata": provider_metadata, "sha256": _canonical_digest(provider_metadata)},
        "approval": {"status": record.get("status"), "version": record.get("version"), "approved_at": record.get("approved_at")},
        "reviewer_feedback": record.get("feedback"),
        "access_history": _store().audit_history(agent_id),
        "decisions": {"last_score": record.get("last_score"), "last_run": record.get("last_run")},
        "replay": safe_report,
        "exported_at": datetime.now(timezone.utc).isoformat(),
    }
    return {**payload, "integrity": {"algorithm": "sha256", "digest": _canonical_digest(payload)}}


def verify_governance_bundle(bundle: dict[str, Any]) -> bool:
    """Verify the envelope digest, not the truth of source claims."""
    if bundle.get("schema") != "reflex.governance-bundle.v1" or bundle.get("integrity", {}).get("algorithm") != "sha256":
        return False
    payload = {key: value for key, value in bundle.items() if key != "integrity"}
    return bundle["integrity"].get("digest") == _canonical_digest(payload)


def _chat(agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    record = _restore_agent(agent_id)
    message = str(payload.get("message", "")).strip()
    if not message or len(message) > 1000:
        raise ValueError("clarification must contain 1 to 1000 characters")
    chat = _AGENT_CHATS.get(agent_id)
    created_chat = chat is None
    if chat is None:
        chat = _remaining_codex_chat(record) if record["provider"] == "codex" else WorkbenchDeterministicChat()
        _AGENT_CHATS[agent_id] = chat
    system = {"role": "system", "content":
              "You are the REFLEX Workbench conversation helper. Clarify intent in plain language only. "
              "Do not create or change code, rules, functions, scores, labels, or external actions. "
              "The registered profile and replay remain the executable proposal. A human must explicitly "
              "stage and approve a revision."}
    if record["profile"] == "live-news":
        messages = [system, {"role": "user", "content": record["goal"]}]
        for turn in record.get("conversation", []):
            messages.extend(({"role": "user", "content": turn["user"]},
                             {"role": "assistant", "content": turn["assistant"]}))
        messages.append({"role": "user", "content": message})
    else:
        session = record.get("session") or _restore_session(record)
        session.model = chat
        if not session.messages:
            session.messages = [{"role": "user", "content": record["goal"]},
                                {"role": "assistant", "content": record.get("report", {}).get("conversation", "") }]
            for turn in record.get("conversation", []):
                session.messages.extend(({"role": "user", "content": turn["user"]},
                                         {"role": "assistant", "content": turn["assistant"]}))
        session.messages.append({"role": "user", "content": message})
        messages = [system, *session.messages]
    response = chat.reply(messages)
    if record["profile"] != "live-news":
        session.messages.append({"role": "assistant", "content": response})
        record["session"] = session
        _SESSIONS[agent_id] = session
    record.setdefault("conversation", []).append({"user": message, "assistant": response,
                                                  "at": datetime.now(timezone.utc).isoformat()})
    if hasattr(chat, "provider_metadata"):
        current_usage = chat.provider_metadata()
        record["provider_metadata"] = (_merge_provider_usage(record.get("provider_metadata", {}), current_usage)
                                        if record["provider"] == "codex" and created_chat
                                        else current_usage)
    _save_agent(record)
    return {"agent": _agent_view(record), "conversation": record["conversation"][-1]}


HTML = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>REFLEX Workbench</title>
<style>
:root{--ink:#14231f;--muted:#64736d;--paper:#f5f6f2;--panel:#fff;--line:#dce3dd;--green:#176b50;--mint:#e1f1e9;--amber:#8a5b06;--amber-bg:#fff2d5;--red:#a44336;--shadow:0 12px 36px #18382a0b}*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.48 Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}button,input,select,textarea{font:inherit}button{cursor:pointer}a{color:var(--green)}.shell{display:grid;grid-template-columns:260px minmax(0,1fr);min-height:100vh}.side{background:#102720;color:#edf4ed;padding:26px 18px;display:flex;flex-direction:column;gap:26px}.brand{display:flex;align-items:center;gap:11px;font-weight:750;font-size:19px;letter-spacing:-.3px}.mark{width:31px;height:31px;border:1px solid #76c59d;border-radius:9px;display:grid;place-items:center;color:#9ae0b7;font-weight:800}.side small{color:#9ab0a5}.side h2{font-size:11px;letter-spacing:1.5px;text-transform:uppercase;color:#9ab0a5;margin:0 0 8px}.nav button,.agent-link{display:flex;width:100%;border:0;background:transparent;color:#deebe3;padding:10px 11px;border-radius:9px;text-align:left;gap:9px}.nav button:hover,.agent-link:hover,.agent-link.active{background:#1b3d31}.agent-link{flex-direction:column;gap:2px}.agent-link span:last-child{font-size:12px;color:#9ab0a5}.agent-list{display:grid;gap:4px}.side-bottom{margin-top:auto;border-top:1px solid #29483c;padding-top:15px;color:#abc0b4;font-size:12px}.main{min-width:0;padding:28px clamp(18px,4vw,52px) 56px}.topline{display:flex;justify-content:space-between;align-items:center;gap:18px;border-bottom:1px solid var(--line);padding-bottom:19px;margin-bottom:27px}.eyebrow{color:var(--green);font-size:11px;letter-spacing:1.4px;text-transform:uppercase;font-weight:750}.topline h1{margin:3px 0 0;font-size:25px;letter-spacing:-.7px}.local{display:flex;align-items:center;gap:7px;color:var(--muted);font-size:12px}.dot{width:8px;height:8px;border-radius:50%;background:#36a978}.hero{display:flex;justify-content:space-between;align-items:flex-end;gap:20px;margin-bottom:22px}.hero h2{font-size:27px;line-height:1.16;letter-spacing:-.8px;margin:6px 0}.hero p{color:var(--muted);max-width:690px;margin:0}.card{background:var(--panel);border:1px solid var(--line);border-radius:15px;box-shadow:var(--shadow);padding:22px;margin-bottom:18px}.form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.field{display:grid;gap:7px}.field.full{grid-column:1/-1}.field label{font-weight:650;font-size:13px}.field small,.hint{font-size:12px;color:var(--muted)}input,select,textarea{width:100%;border:1px solid #cbd7cf;border-radius:9px;background:white;color:var(--ink);padding:11px 12px;outline:none}textarea{min-height:76px;resize:vertical}input:focus,select:focus,textarea:focus{border-color:#469773;box-shadow:0 0 0 3px #3c9a6c1b}.actions{display:flex;gap:10px;flex-wrap:wrap;margin-top:17px}.btn{border:1px solid var(--line);background:white;color:var(--ink);padding:10px 15px;border-radius:9px;font-weight:650}.btn:hover{border-color:#98b7a5}.btn.primary{background:var(--green);border-color:var(--green);color:white}.btn.primary:hover{background:#105a43}.btn:disabled{opacity:.48;cursor:not-allowed}.notice{padding:12px 14px;border-radius:9px;background:#f0f4f0;color:#58675f;margin:12px 0}.notice.warn{background:var(--amber-bg);color:var(--amber)}.notice.error{background:#fce9e6;color:var(--red)}.hidden{display:none!important}.agent-head{display:flex;justify-content:space-between;gap:20px;align-items:flex-start}.agent-head h2{font-size:24px;margin:5px 0}.chips{display:flex;gap:8px;flex-wrap:wrap}.chip{border:1px solid var(--line);border-radius:99px;padding:5px 10px;font-size:12px;background:white}.chip.status{background:var(--mint);border-color:#c5e5d2;color:var(--green);font-weight:700}.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-top:18px}.metric{border:1px solid var(--line);border-radius:10px;padding:13px}.metric strong{display:block;font-size:22px;letter-spacing:-.5px}.metric span{color:var(--muted);font-size:12px}.tabs{display:flex;gap:4px;border-bottom:1px solid var(--line);margin:22px 0 16px}.tab{background:transparent;border:0;padding:9px 13px;color:var(--muted);border-bottom:2px solid transparent}.tab.active{color:var(--green);border-color:var(--green);font-weight:700}.tab-panel{display:none}.tab-panel.active{display:block}.evidence{border:1px solid var(--line);border-radius:10px;padding:14px;margin:10px 0;background:white}.evidence-head{display:flex;justify-content:space-between;gap:15px}.evidence h3{margin:0;font-size:15px}.evidence p{margin:7px 0;color:var(--muted);font-size:13px}.mono{font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;word-break:break-all;color:#48564f}.kv{display:grid;grid-template-columns:160px minmax(0,1fr);gap:6px 12px;font-size:13px}.kv b{color:#58675f}.pill{font-size:11px;padding:4px 8px;border-radius:99px;background:#f1f4f0}.pill.alert{background:#fff0d2;color:#895d08}.pill.normal{background:#e8f3ec;color:#2c704d}.empty{text-align:center;padding:42px 15px;color:var(--muted)}.toast{position:fixed;right:22px;bottom:20px;max-width:min(420px,calc(100vw - 36px));background:#17372b;color:#f2fff6;padding:14px 17px;border-radius:10px;box-shadow:var(--shadow);z-index:5}.footer-note{font-size:12px;color:var(--muted);margin-top:20px}.profile-info{display:flex;gap:10px;align-items:flex-start}.profile-icon{width:34px;height:34px;flex:0 0 auto;border-radius:10px;background:var(--mint);color:var(--green);display:grid;place-items:center;font-weight:750}.separator{border:0;border-top:1px solid var(--line);margin:20px 0}
.workflow{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:10px;margin:0 0 18px}.workflow-step{position:relative;min-height:128px;padding:15px 14px;background:linear-gradient(145deg,#fff,#f1f6f2);border:1px solid var(--line);border-radius:13px}.workflow-step:not(:last-child):after{content:"→";position:absolute;right:-11px;top:20px;color:#5b9476;font-weight:800;z-index:1}.workflow-step b{display:block;margin:8px 0 4px;font-size:14px}.workflow-step p{margin:0;color:var(--muted);font-size:12px;line-height:1.4}.step-no{width:25px;height:25px;display:grid;place-items:center;border-radius:8px;background:#dcefe4;color:#176b50;font-size:12px;font-weight:800}.workflow-label{display:flex;align-items:center;gap:9px;margin-bottom:11px}.workflow-label h3{margin:0;font-size:17px}.phase-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:0 0 19px}.phase{padding:13px 15px;border-radius:11px;background:#eef4ef;border:1px solid #d7e4da}.phase.approval{background:#fff7e7;border-color:#f0dfb5}.phase.runtime{background:#eef3f9;border-color:#d9e2ef}.phase strong{display:block;margin-bottom:3px}.phase span{font-size:12px;color:#5c6a63}.overview{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-bottom:18px}.overview-card{background:linear-gradient(130deg,#183c2e,#245c43);color:#f2fff6;border-radius:13px;padding:17px}.overview-card strong{display:block;font-size:24px;letter-spacing:-.5px}.overview-card span{font-size:12px;color:#c6dccd}.overview-title{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px}.overview-title h3{font-size:16px;margin:0}.overview-title span{font-size:11px;color:var(--muted)}
.compare{display:grid;grid-template-columns:110px minmax(0,1fr) 38px;gap:8px;align-items:center;margin-top:8px;font-size:12px}.compare-track{height:9px;border-radius:99px;background:#e8eee9;overflow:hidden}.compare-fill{height:100%;border-radius:99px;background:#719b7d}.compare-fill.new{background:#d2a03d}
@media(max-width:900px){.shell{grid-template-columns:210px minmax(0,1fr)}.metrics{grid-template-columns:repeat(2,1fr)}}@media(max-width:650px){.shell{display:block}.side{padding:14px 16px;gap:12px}.side section,.side-bottom{display:none}.brand{font-size:17px}.main{padding:20px 14px 40px}.topline h1{font-size:21px}.topline{margin-bottom:20px}.form-grid{grid-template-columns:1fr}.field.full{grid-column:auto}.hero{display:block}.metrics{grid-template-columns:repeat(2,1fr)}.agent-head{display:block}.kv{grid-template-columns:120px minmax(0,1fr)}}
@media(max-width:760px){.workflow{grid-template-columns:1fr 1fr}.workflow-step{min-height:0}.workflow-step:after{display:none}.workflow-step:last-child{grid-column:1/-1}.overview{grid-template-columns:1fr}.phase-grid{grid-template-columns:1fr}}
.auth-gate{position:fixed;inset:0;background:#102720e8;display:grid;place-items:center;padding:20px;z-index:20}.auth-card{background:white;border-radius:16px;padding:28px;max-width:430px;width:100%;box-shadow:0 24px 80px #0004}.auth-card h2{margin:8px 0}.auth-card p{color:var(--muted)}
</style></head>
<body><div class="shell"><aside class="side"><div class="brand"><span class="mark">R</span><span>REFLEX Workbench</span></div>
<section class="nav"><h2>Workspace</h2><button id="newNav">＋ &nbsp;Create review agent</button><button id="agentsNav">◷ &nbsp;My agents</button></section>
<section><h2>Agents</h2><div class="agent-list" id="agentList"></div></section>
<div class="side-bottom">Local workspace · no external actions<br>Versions and evidence stay on this computer.</div></aside>
<main class="main"><header class="topline"><div><div class="eyebrow">Review-first intelligence</div><h1 id="pageTitle">REFLEX Workbench</h1></div><div class="local"><span class="dot"></span> Running on this computer <button id="logoutBtn" class="btn">Sign out</button></div></header>
<section id="createView"><div class="hero"><div><div class="eyebrow">New agent · design, approve, run</div><h2>What should a reviewer look for?</h2><p>REFLEX turns a human review goal into a bounded, testable review process. You inspect what it would flag before the approved version can score new events.</p></div></div>
<div class="overview-title"><h3>How REFLEX works</h3><span>Every finding stays linked to its evidence</span></div><div class="workflow" aria-label="REFLEX review workflow">
<article class="workflow-step"><span class="step-no">1</span><b>Choose event sources</b><p>Use a saved sample or supported local feed. Historical labels stay out of authoring.</p></article>
<article class="workflow-step"><span class="step-no">2</span><b>Build a lens</b><p>A lens reads events through registered, typed functions and produces evidence-linked findings.</p></article>
<article class="workflow-step"><span class="step-no">3</span><b>Shape a Reaction</b><p>A Reaction connects the approved lens to a review-only path. No generated code runs.</p></article>
<article class="workflow-step"><span class="step-no">4</span><b>Human review</b><p>Inspect replay examples, counts, limits, and the version before you approve it.</p></article>
<article class="workflow-step"><span class="step-no">5</span><b>Feedback & replay</b><p>Reviewer context stages a new version; replay it and approve separately.</p></article></div>
<div class="phase-grid"><div class="phase"><strong>Design · explore first</strong><span>Describe the goal, map available fields, and review historical evidence. Nothing is active yet.</span></div><div class="phase approval"><strong>Approval · an explicit human gate</strong><span>Save a version only after inspecting its replay. Revisions require another approval.</span></div><div class="phase runtime"><strong>Runtime · deterministic scoring</strong><span>Approved registered functions score new events and store evidence locally. No LLM calls per event and no external actions.</span></div><div class="phase"><strong>Feedback · scoped learning</strong><span>Corrections are candidates with scope and provenance, not silent edits to the running version.</span></div></div>
<div class="overview-title"><h3>Your review agents</h3><span id="agentCount">0 saved</span></div><div class="overview" id="agentOverview" aria-live="polite"></div>
<div class="card"><div class="form-grid"><div class="field"><label for="profile">Data source and profile</label><select id="profile"></select><small id="profileNote"></small></div>
<div class="field"><label for="name">Agent name <span class="hint">optional</span></label><input id="name" placeholder="e.g. Morning portfolio watch"></div>
<div class="field full"><label for="goal">What should it bring to review?</label><textarea id="goal" placeholder="Review unusually quiet taxi-demand periods for a human analyst."></textarea></div>
<div class="field"><label for="rationale">Why is this review useful?</label><textarea id="rationale" placeholder="A sharp change may indicate a service interruption or data issue."></textarea></div>
<div class="field"><label for="reviewRate">Review budget</label><select id="reviewRate"><option value="0.01">1% of calibration rows</option><option value="0.02">2%</option><option value="0.05">5%</option><option value="0.1">10%</option><option value="0.2">20%</option></select><small>Applied to calibration for anomaly profiles. The replay reports actual counts.</small></div>
<div class="field"><label for="provider">Conversation</label><select id="provider"><option value="deterministic">Fixed workflow · no model call</option><option value="codex">Codex Luna · one bounded call</option></select><small>Model may summarize or clarify. It cannot add executable code.</small></div></div>
<div class="actions"><button class="btn primary" id="createBtn">Build and replay →</button></div><div id="createError" class="notice error hidden"></div></div>
<div class="notice">All scoring uses registered, review-only functions. The Workbench listens on localhost and does not trade, publish, or send messages.</div>
<div id="profileCards"></div></section>
<div class="notice"><b>Optional semantic grounding demo.</b> A separate synthetic Builder example uses NVIDIA Auto Ontology's pinned local schema extractor, then asks Codex Luna to propose a source-evidenced ontology. REFLEX validates the typed proposal before replay and separate approval. It requires its own isolated environment. See <code>examples/reflex-builder/auto-ontology/README.md</code>.</div>
<div class="card"><div class="overview-title"><h3>How ontology discovery becomes a REFLEX step</h3><span>Source changes create review work; they never silently activate mappings</span></div>
<div class="workflow" aria-label="Ontology discovery lifecycle">
<article class="workflow-step"><span class="step-no">1</span><b>Profile the source</b><p>A deterministic Lens records the source fingerprint, table/field evidence, and relationship hypotheses.</p></article>
<article class="workflow-step"><span class="step-no">2</span><b>Detect change</b><p>Identical retries deduplicate. Data or schema changes get a new profile event; old versions remain recorded.</p></article>
<article class="workflow-step"><span class="step-no">3</span><b>Request authoring</b><p>Only an explicit authoring request calls Luna by default (or the optional OpenAI provider, whose live use is not verified here). A typed candidate is staged; ambiguities stop the run.</p></article>
<article class="workflow-step"><span class="step-no">4</span><b>Replay dependencies</b><p>Separate deterministic Reactions validate physical fields and relationships against the current source. Stale candidates fail closed.</p></article>
<article class="workflow-step"><span class="step-no">5</span><b>Approve a version</b><p>A person approves only after replay passes. Scoring remains deterministic with zero runtime model calls.</p></article></div>
<div class="phase-grid"><div class="phase"><strong>Before approval</strong><span>New ontology versions are staged evidence. They cannot become active or replace the approved version.</span></div><div class="phase approval"><strong>After source evolution</strong><span>The previous approval stays in the audit trail but is unsafe for the changed source until a fresh candidate passes replay and receives explicit approval.</span></div></div>
<p class="hint">This is a separate CLI lifecycle, not an ontology editor inside Workbench. Runnable local example: <code>uv run reflex ontology lifecycle demo --workspace /tmp/reflex-ontology-lifecycle-demo</code>. The demo uses a labeled deterministic authoring test double; explicit lifecycle authoring defaults to Codex Luna. An approved ontology records source meaning; a domain adapter must still map it into features before a detector Lens or scoring Reaction exists.</p></div>

<section id="detailView" class="hidden"><div class="card"><div class="agent-head"><div><div class="eyebrow" id="agentType">Review agent</div><h2 id="agentName"></h2><div class="chips"><span class="chip status" id="agentStatus"></span><span class="chip" id="agentVersion"></span><span class="chip" id="agentProvider"></span></div></div><div class="actions" style="margin-top:0"><button class="btn" id="bundleBtn">Download governance bundle</button><button class="btn" id="runBtn">Run / score</button><button class="btn primary" id="approveBtn">Approve version</button></div></div>
<p id="agentGoal" class="hint"></p><div id="stateNotice" class="notice"></div><div class="metrics" id="metrics"></div></div>
<div class="tabs" role="tablist"><button class="tab active" data-tab="replay">Replay</button><button class="tab" data-tab="evidence">Evidence</button><button class="tab" data-tab="feedback">Feedback & revision</button><button class="tab" data-tab="activity">Activity</button><button class="tab" data-tab="streams">Event intake</button></div>
<section class="tab-panel active" id="panel-replay"><div class="card"><h3>Historical replay</h3><p class="hint">Review examples and the measured counts before approval. Hidden labels are never used to fit the proposal.</p><div id="replayContent"></div></div><div class="card"><h3>Clarify in plain language</h3><p class="hint">Ask about the profile or explain the goal. Replies do not change the registered scoring function; use Feedback to stage a replayed revision.</p><div id="chatHistory"></div><div class="field"><label for="chatMessage">Your message</label><textarea id="chatMessage" placeholder="Can this distinguish a one-off low point from a sustained quiet period?"></textarea></div><div class="actions"><button class="btn" id="chatBtn">Send clarification</button></div></div></section>
<section class="tab-panel" id="panel-evidence"><div class="card"><h3>Evidence and review queue</h3><div id="evidenceContent"></div></div></section>
<section class="tab-panel" id="panel-feedback"><div class="card"><h3>Record reviewer context</h3><p class="hint">Choose evidence, describe the correction, then inspect the revised replay. A correction is only active after separate approval.</p><div class="form-grid"><div class="field"><label for="feedbackEvent">Evidence event</label><select id="feedbackEvent"></select></div><div class="field"><label for="feedbackRate">Revised review budget</label><select id="feedbackRate"><option value="0.01">1%</option><option value="0.02">2%</option><option value="0.05" selected>5%</option><option value="0.1">10%</option><option value="0.2">20%</option></select></div><div class="field full"><label for="feedbackContext">Reviewer context</label><textarea id="feedbackContext" placeholder="Why should this evidence change the review process? Include scope or validity context."></textarea></div></div><div class="actions"><button class="btn primary" id="feedbackBtn">Stage revision and replay</button><button class="btn" id="approveFeedbackBtn">Approve revision</button><button class="btn" id="rejectFeedbackBtn">Reject and restore approved version</button></div><div id="feedbackResult"></div></div></section>
<section class="tab-panel" id="panel-activity"><div class="card"><h3>Version and provider record</h3><div id="activityContent"></div></div></section>
<section class="tab-panel" id="panel-streams"><div class="card"><h3>Append-only source intake</h3><p class="hint">Local JSONL sources only. Intake runs the approved Reaction without model calls or external actions.</p><div id="streamContent"></div></div></section>
<div class="footer-note">A review score is a lead for human inspection, not a verified anomaly or investment conclusion.</div></section>
<div id="toast" class="toast hidden" role="status" aria-live="polite"></div>
</main></div>
<section id="authGate" class="auth-gate"><div class="auth-card"><div class="mark">R</div><h2>Sign in to this Workbench</h2><p>Enter the local access token printed when the server was first started. Tokens are stored only for this browser tab.</p><div class="field"><label for="authToken">Access token</label><input id="authToken" type="password" autocomplete="current-password"></div><div class="actions"><button id="loginBtn" class="btn primary">Continue locally</button></div><div id="authError" class="notice error hidden"></div></div></section>
<script>
const $=s=>document.querySelector(s);let profiles=[],agents=[],current=null;
let token=sessionStorage.getItem("reflex-workbench-token")||"";
async function api(path,body){const headers={"Content-Type":"application/json"};if(token)headers.Authorization="Bearer "+token;const response=await fetch(path,{method:body?"POST":"GET",headers,body:body?JSON.stringify(body):undefined});const data=await response.json();if(!response.ok)throw new Error(data.error||"Request failed");return data}
function toast(text){const el=$("#toast");el.textContent=text;el.classList.remove("hidden");setTimeout(()=>el.classList.add("hidden"),3600)}
function esc(x){return String(x??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]))}
function showCreate(){current=null;$("#createView").classList.remove("hidden");$("#detailView").classList.add("hidden");$("#pageTitle").textContent="Create review agent";}
function showDetail(){ $("#createView").classList.add("hidden");$("#detailView").classList.remove("hidden");$("#pageTitle").textContent=current.name;renderDetail();}
function profileFor(id){return profiles.find(p=>p.id===id)||{}}
async function refresh(){profiles=await api("/api/profiles");agents=await api("/api/agents");const select=$("#profile");select.innerHTML=profiles.map(p=>`<option value="${esc(p.id)}" ${p.available?"":"disabled"}>${esc(p.name)}${p.available?"":" · unavailable"}</option>`).join("");select.onchange=()=>{$("#profileNote").textContent=profileFor(select.value).note||"";const news=select.value==="live-news";$("#reviewRate").disabled=news;$("#reviewRate").closest(".field").querySelector("small").textContent=news?"The registered news lens has a fixed review policy; this budget does not apply.":"Applied to calibration for anomaly and sample Builder profiles. The replay reports actual counts."};select.dispatchEvent(new Event("change"));$("#profileCards").innerHTML=profiles.map(p=>`<div class="card profile-info"><span class="profile-icon">${p.id==="nyc-taxi"?"A":p.id.includes("news")?"N":"P"}</span><div><b>${esc(p.name)}</b><div class="hint">${esc(p.kind)} · ${p.available?"Ready":"Source not installed"}</div><div class="hint">${esc(p.note)}</div></div></div>`).join("");renderAgentList();}
function renderAgentList(){const list=$("#agentList");list.innerHTML=agents.length?agents.map(a=>`<button class="agent-link ${current?.agent_id===a.agent_id?"active":""}" data-id="${esc(a.agent_id)}"><b>${esc(a.name)}</b><span>${esc(a.status)} · ${esc(a.version)}</span></button>`).join(""):`<span class="hint">No agents yet</span>`;list.querySelectorAll("button").forEach(b=>b.onclick=()=>openAgent(b.dataset.id));const overview=$("#agentOverview");if(!overview)return;$("#agentCount").textContent=`${agents.length} saved`;overview.innerHTML=agents.length?agents.slice(0,3).map(a=>{const s=a.summary||{};return `<button class="overview-card" data-id="${esc(a.agent_id)}" style="text-align:left;border:0;cursor:pointer" aria-label="Open ${esc(a.name)}, ${esc(a.status)}, version ${esc(a.version)}"><strong>${esc(s.events??0)} <small style="font-size:13px;font-weight:500">events in replay</small></strong><span>${esc(a.name)} · ${esc(a.status)} · ${esc(a.version)} · ${esc(s.matches??0)} review flags</span></button>`}).join(""):`<div class="card" style="grid-column:1/-1;margin:0"><b>No saved agents yet</b><div class="hint">Build a proposal below. After replay and approval, measured counts will appear here.</div></div>`;overview.querySelectorAll("button[data-id]").forEach(b=>b.onclick=()=>openAgent(b.dataset.id));}
async function openAgent(id){const data=await api(`/api/agents/${encodeURIComponent(id)}`);try{data.streams=await api(`/api/agents/${encodeURIComponent(id)}/streams`)}catch{}current=data;showDetail();renderAgentList();}
function metric(label,value){return `<div class="metric"><strong>${esc(value??"—")}</strong><span>${esc(label)}</span></div>`}
function exampleCard(item){if(!item)return "";const event=item.event||item;const result=item.result||item;const title=event.attributes?.headline||event.headline||event.event_id||result.event_id||"Replay example";const flags=result.is_anomaly??result.review??result.action==="review";const ev=event.event_id||result.event_id||"";const link=item.url?` · <a href="${esc(item.url)}" target="_blank" rel="noopener">Open source</a>`:"";return `<article class="evidence"><div class="evidence-head"><h3>${esc(title)}</h3><span class="pill ${flags?"alert":"normal"}">${flags?"Review candidate":"No review flag"}</span></div><p>${esc(JSON.stringify(result.value||result).slice(0,340))}</p><div class="mono">Event ${esc(ev)} ${result.evidence_ids?"· Evidence "+esc(result.evidence_ids.join(", ")):""}${link}</div></article>`}
function renderDetail(){const a=current.agent,r=current.report||{},sum=a.summary||{},profile=profileFor(a.profile);$("#agentType").textContent=profile.kind||"Review agent";$("#agentName").textContent=a.name;$("#agentStatus").textContent=a.status;$("#agentVersion").textContent=a.version;$("#agentProvider").textContent=a.provider==="codex"?"Codex Luna · measured":"Deterministic · no model call";$("#agentGoal").textContent=a.goal+" — "+a.rationale;$("#stateNotice").textContent=a.status==="staged"?"This version is staged. Inspect its replay, then explicitly approve it before scoring new events.":a.status==="shadow"?"Approved for shadow mode. Polling records source events and review findings locally; no external action is enabled.":a.status==="staged revision"?"A revised version is waiting for review and approval.":"Approved and ready for review-only scoring.";$("#approveBtn").disabled=!(a.status==="staged"||a.status==="staged revision");$("#approveBtn").textContent=a.status==="staged revision"?"Approve revised version":"Approve version";$("#runBtn").disabled=!(a.status==="approved"||a.status==="shadow");
const cal=sum.calibration;$("#metrics").innerHTML=metric(a.profile==="live-news"?"Saved source articles":"Replay rows",sum.events)+metric(a.profile==="live-news"?"Matched articles":"Review flags",sum.matches)+metric(a.profile==="nyc-taxi"?"Review cases":"Flagged examples",sum.alerts)+metric(cal?"Calibration cutoff":"Version",cal&&cal.threshold!==undefined?Number(cal.threshold).toPrecision(4):a.version);
const calDetails=cal?(cal.split_counts?`<b>Chronological splits</b><span>${esc(JSON.stringify(cal.split_counts))}</span><b>Calibration policy</b><span>${esc(cal.review_rate)} · ${esc(cal.calibration_alerts)} calibration alerts</span>`:`<b>Calibration sample</b><span>${esc(cal.calibration_rows)} rows · requested ${esc(cal.requested_review_rate)} review rate · ${esc(cal.calibration_alerts)} alerts</span><b>Selected candidate</b><span>${esc(cal.selected_candidate)}</span>`):"";const examples=a.profile==="live-news"?(r.replay?.examples||[]):a.profile==="nyc-taxi"?(sum.examples||[]):(r.replay?.examples||[]);const conversation=r.conversation?`<div class="notice"><b>Conversation note</b><br>${esc(r.conversation)}</div>`:r.candidate?.summary?`<div class="notice"><b>Goal mapping</b><br>${esc(r.candidate.summary)}</div>`:"";$("#replayContent").innerHTML=`${conversation}<div class="kv"><b>Goal</b><span>${esc(a.goal)}</span><b>Source</b><span>${esc(a.source)}</span>${calDetails}<b>Limit</b><span>${esc(sum.limitation||"Historical feed or synthetic replay; no expert labels supplied.")}</span></div><hr class="separator">${examples.length?examples.map(exampleCard).join(""):`<div class="empty">No matching examples in this saved replay.</div>`}`;
$("#chatHistory").innerHTML=(current.conversation||[]).map(c=>`<div class="evidence"><b>You</b><p>${esc(c.user)}</p><b>Workbench</b><p>${esc(c.assistant)}</p></div>`).join("");
const liveQueue=current.last_run?.review_queue||[];const liveScore=current.last_score?`<div class="notice"><b>Latest new event score</b><br>${esc(JSON.stringify(current.last_score))}</div>`:"";const queueMarkup=liveQueue.length?`<div class="notice">Latest local poll · ${esc(current.last_run.new_native_events)} new article editions · ${esc(liveQueue.length)} stored findings</div>${liveQueue.map(exampleCard).join("")}`:"";$("#evidenceContent").innerHTML=liveScore+queueMarkup+(examples.length?examples.map(exampleCard).join(""):`<div class="empty">Run the approved agent to add current evidence.</div>`);const select=$("#feedbackEvent");const rows=a.profile==="live-news"?(r.replay?.examples||[]):a.profile==="nyc-taxi"?(sum.examples||[]):(r.replay?.examples||[]);select.innerHTML=rows.map(x=>{const e=x.event||x;const id=e.event_id||x.event_id||x.evidence_ids?.[0]||"";const title=e.attributes?.headline||e.headline||id;return `<option value="${esc(id)}">${esc(title)} · ${esc(id)}</option>`}).join("");if(!rows.length)select.innerHTML="<option value=''>No source evidence available</option>";
const before=Number(current.feedback?.before_alerts),after=Number(current.feedback?.after_alerts),scale=Math.max(before||0,after||0,1);const replayCompare=Number.isFinite(before)&&Number.isFinite(after)?`<div role="img" aria-label="Replay comparison: approved version ${before} review flags; proposed version ${after} review flags"><div class="compare"><b>Approved version</b><div class="compare-track"><div class="compare-fill" style="width:${Math.max(2,100*before/scale)}%"></div></div><span>${before}</span></div><div class="compare"><b>Proposed version</b><div class="compare-track"><div class="compare-fill new" style="width:${Math.max(2,100*after/scale)}%"></div></div><span>${after}</span></div></div>`:"";$("#feedbackResult").innerHTML=current.feedback?`<div class="notice ${current.feedback.status==="approved"?"":"warn"}"><b>${esc(current.feedback.status)}</b> · ${esc(current.feedback.note||current.feedback.summary||"")}<br>Before ${esc(current.feedback.before_alerts??current.feedback.replay?.would_suppress_review_findings??"—")} · after ${esc(current.feedback.after_alerts??current.feedback.replay?.affected_events??"—")}${replayCompare}</div>`:"";$("#approveFeedbackBtn").disabled=!(current.feedback&&(current.feedback.status==="replayed_pending_approval"||current.feedback.status==="proposed"));$("#rejectFeedbackBtn").disabled=!(current.feedback&&(current.feedback.status==="replayed_pending_approval"||current.feedback.status==="proposed"));
const pm=a.provider_metadata||{};$("#activityContent").innerHTML=`<div class="kv"><b>Agent ID</b><span class="mono">${esc(a.agent_id)}</span><b>Created</b><span>${esc(a.created_at)}</span><b>Provider</b><span>${esc(pm.provider||a.provider)}</span><b>Calls used</b><span>${esc(pm.calls_used??0)} ${pm.total_tokens?"· tokens "+esc(JSON.stringify(pm.total_tokens)):""}</span><b>Safety</b><span>Review only · no tools or external actions</span><b>Stored data</b><span>${esc(a.source)}</span></div>`;const streams=current.streams||[];$("#streamContent").innerHTML=streams.length?streams.map(s=>`<article class="evidence"><div class="evidence-head"><h3>${esc(s.source_id)}</h3><span class="pill ${s.status==="ready"?"normal":"alert"}">${esc(s.status)}</span></div><div class="kv"><b>Cursor</b><span>line ${esc(s.line_number)} · byte ${esc(s.byte_offset)}</span><b>Handled</b><span>${esc(s.processed_count)} unique · ${esc(s.duplicate_count)} duplicates · ${esc(s.late_count)} late</span><b>Last poll</b><span>${esc(s.last_poll_at||"not polled")}</span><b>Pending review</b><span>${esc(s.pending_review||"none")}</span><b>Last error</b><span>${esc(s.last_error||"none")}</span></div></article>`).join(""):`<div class="empty">No append-only local sources registered for this agent. Set up an approved Builder agent with <span class="mono">reflex stream</span>.</div>`;}
$("#newNav").onclick=showCreate;$("#agentsNav").onclick=()=>{showCreate();if(agents.length)openAgent(agents[0].agent_id)};document.querySelectorAll(".tab").forEach(btn=>btn.onclick=()=>{document.querySelectorAll(".tab,.tab-panel").forEach(x=>x.classList.remove("active"));btn.classList.add("active");$("#panel-"+btn.dataset.tab).classList.add("active")});
$("#createBtn").onclick=async()=>{const btn=$("#createBtn");btn.disabled=true;$("#createError").classList.add("hidden");try{const created=await api("/api/agents",{profile:$("#profile").value,name:$("#name").value,goal:$("#goal").value,rationale:$("#rationale").value,provider:$("#provider").value,review_rate:Number($("#reviewRate").value)});await refresh();await openAgent(created.agent_id);toast("Agent staged. Review the replay before approval.")}catch(e){$("#createError").textContent=e.message;$("#createError").classList.remove("hidden")}finally{btn.disabled=false}};
$("#bundleBtn").onclick=async()=>{try{const bundle=await api("/api/agents/"+current.agent.agent_id+"/governance");const blob=new Blob([JSON.stringify(bundle,null,2)],{type:"application/json"});const link=document.createElement("a");link.href=URL.createObjectURL(blob);link.download=current.agent.agent_id+"-governance.json";link.click();URL.revokeObjectURL(link.href);toast("Governance bundle downloaded with SHA-256 integrity digest.")}catch(e){toast(e.message)}};
$("#approveBtn").onclick=async()=>{try{await api(`/api/agents/${current.agent.agent_id}/approve`,{});await openAgent(current.agent.agent_id);await refresh();toast("Approved version saved locally.")}catch(e){toast(e.message)}};
$("#runBtn").onclick=async()=>{const a=current.agent;try{let body={};if(a.profile==="live-news"){body={source:"ft",limit:2}}else{const value=prompt(a.profile==="nyc-taxi"?"Taxi passengers for the next half-hour sample":"Numeric event value to score",a.profile==="nyc-taxi"?"0":"420");if(value===null)return;const now=new Date().toISOString();body={event:{event_id:"workbench-new-"+Date.now(),event_type:a.profile==="nyc-taxi"?"nyc_taxi.passengers":"payment.review",event_time:now,entity_ids:["workbench-demo"],attributes:a.profile==="nyc-taxi"?{passengers:Number(value)}:{amount:Number(value)}}}}const result=await api(`/api/agents/${a.agent_id}/score`,body);current.last_run=result.run||null;current.last_score=result.result||null;await openAgent(a.agent_id);toast(a.profile==="live-news"?`Poll complete · ${result.run.new_native_events} new source editions.`:`Scored new event · ${result.result.action||"review"}.`)}catch(e){toast(e.message)}};
$("#feedbackBtn").onclick=async()=>{try{const result=await api(`/api/agents/${current.agent.agent_id}/feedback`,{event_id:$("#feedbackEvent").value,context:$("#feedbackContext").value,review_rate:Number($("#feedbackRate").value)});await openAgent(current.agent.agent_id);document.querySelector('[data-tab="feedback"]').click();toast("Revision staged. Inspect its replay before approval.")}catch(e){$("#feedbackResult").innerHTML=`<div class="notice error">${esc(e.message)}</div>`}};
$("#chatBtn").onclick=async()=>{const message=$("#chatMessage").value;try{await api(`/api/agents/${current.agent.agent_id}/chat`,{message});$("#chatMessage").value="";await openAgent(current.agent.agent_id);document.querySelector('[data-tab="replay"]').click();toast("Clarification saved. The scoring profile did not change.")}catch(e){toast(e.message)}};
$("#approveFeedbackBtn").onclick=async()=>{try{await api(`/api/agents/${current.agent.agent_id}/feedback/approve`,{});await openAgent(current.agent.agent_id);document.querySelector('[data-tab="feedback"]').click();await refresh();toast("Reviewer revision approved and versioned.")}catch(e){toast(e.message)}};
$("#rejectFeedbackBtn").onclick=async()=>{try{await api("/api/agents/"+current.agent.agent_id+"/feedback/reject",{});await openAgent(current.agent.agent_id);document.querySelector('[data-tab="feedback"]').click();await refresh();toast("Revision rejected; approved version restored.")}catch(e){toast(e.message)}};
$("#loginBtn").onclick=async()=>{try{token=$("#authToken").value.trim();await api("/api/me");sessionStorage.setItem("reflex-workbench-token",token);$("#authGate").classList.add("hidden");await refresh()}catch(e){token="";$("#authError").textContent=e.message;$("#authError").classList.remove("hidden")}};
$("#logoutBtn").onclick=()=>{sessionStorage.removeItem("reflex-workbench-token");token="";$("#authGate").classList.remove("hidden")};
if(token){api("/api/me").then(()=>{$("#authGate").classList.add("hidden");return refresh()}).catch(()=>{$("#authGate").classList.remove("hidden")})}
</script></body></html>'''


class Handler(BaseHTTPRequestHandler):
    server_version = "REFLEXWorkbench/1.0"

    def log_message(self, fmt, *args):
        # Keep the local UI quiet; server failures still reach API responses.
        return

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, value: Any) -> None:
        self._send(status, json.dumps(value, default=str).encode(), "application/json; charset=utf-8")

    def _authenticate(self):
        header = self.headers.get("Authorization", "")
        user = _store().authenticate(header[7:].strip()) if header.startswith("Bearer ") else None
        if user is None:
            self._json(401, {"error": "sign in with a local Workbench access token"})
            return None
        _REQUEST.user = user
        return user

    @staticmethod
    def _forget_agent(agent_id: str) -> None:
        with _LOCK:
            _AGENTS.pop(agent_id, None)
            _SESSIONS.pop(agent_id, None)
            _AGENT_CHATS.pop(agent_id, None)

    def _body(self) -> dict[str, Any]:
        size = int(self.headers.get("Content-Length", "0"))
        if size < 2 or size > 100_000:
            raise ValueError("request body must be valid JSON under 100 KB")
        body = json.loads(self.rfile.read(size))
        if not isinstance(body, dict):
            raise ValueError("request body must be a JSON object")
        return body

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self._send(200, HTML.encode(), "text/html; charset=utf-8")
            return
        user = self._authenticate()
        if user is None:
            return
        if parsed.path == "/api/me":
            self._json(200, user)
            return
        if parsed.path == "/api/users":
            if user["role"] != "admin":
                self._json(403, {"error": "administrator role required"})
                return
            self._json(200, _store().list_users())
            return
        if parsed.path == "/api/profiles":
            self._json(200, _profiles())
            return
        if parsed.path == "/api/agents":
            self._json(200, _list_agents(user))
            return
        if parsed.path.startswith("/api/agents/") and parsed.path.endswith("/governance"):
            agent_id = parsed.path.split("/")[3]
            try:
                self._forget_agent(agent_id)
                _authorize_agent(agent_id)
                self._json(200, governance_bundle(agent_id))
            except PermissionError as error:
                self._json(403, {"error": str(error)})
            except ValueError as error:
                self._json(404, {"error": str(error)})
            return
        if parsed.path.startswith("/api/agents/") and parsed.path.endswith("/streams"):
            agent_id = parsed.path.split("/")[3]
            try:
                self._forget_agent(agent_id)
                _authorize_agent(agent_id)
                from .streaming import StreamCheckpointStore
                self._json(200, StreamCheckpointStore(WORKBENCH_DIR / "streams.sqlite").list_agent(agent_id))
            except PermissionError as error:
                self._json(403, {"error": str(error)})
            except ValueError as error:
                self._json(404, {"error": str(error)})
            return
        if parsed.path.startswith("/api/agents/"):
            agent_id = parsed.path.split("/")[3]
            try:
                self._forget_agent(agent_id)
                _authorize_agent(agent_id)
                self._json(200, _agent_detail(agent_id))
            except PermissionError as error:
                self._json(403, {"error": str(error)})
            except ValueError as error:
                self._json(404, {"error": str(error)})
            except Exception:
                self._json(500, {"error": "Workbench read failed; see local server output."})
            return
        self._json(404, {"error": "not found"})

    def do_HEAD(self):
        if urlparse(self.path).path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
        else:
            self.send_error(404)

    def do_POST(self):
        try:
            user = self._authenticate()
            if user is None:
                return
            if user["role"] == "reader":
                self._json(403, {"error": "reader role cannot change Workbench state"})
                return
            payload = self._body()
            path = urlparse(self.path).path.strip("/").split("/")
            status, result, target_id, before = 200, None, None, None
            with _store().transaction():
                if path == ["api", "users"]:
                    if user["role"] != "admin":
                        raise PermissionError("administrator role required")
                    result, token = _store().create_user(str(payload.get("user_id", "")), str(payload.get("role", "reader")))
                    result["token"] = token
                    _store().append_audit(user["user_id"], "user.create", details={"user_id": result["user_id"], "role": result["role"]})
                    status = 201
                elif path == ["api", "agents"]:
                    result = _create_agent(payload)
                    target_id = result["agent_id"]
                    _store().append_audit(user["user_id"], "agent.create", target_id, after=_store().get_agent(target_id))
                    status = 201
                elif len(path) >= 4 and path[:2] == ["api", "agents"]:
                    target_id = path[2]
                    self._forget_agent(target_id)
                    before = _authorize_agent(target_id)
                    if len(path) == 4 and path[3] == "approve":
                        result = _approve(target_id)
                    elif len(path) == 4 and path[3] == "score":
                        result = _score(target_id, payload)
                    elif len(path) == 4 and path[3] == "chat":
                        result = _chat(target_id, payload)
                    elif len(path) == 4 and path[3] == "feedback":
                        result = _feedback(target_id, payload)
                    elif len(path) == 5 and path[3:] == ["feedback", "approve"]:
                        result = _approve_feedback(target_id)
                    elif len(path) == 5 and path[3:] == ["feedback", "reject"]:
                        result = _reject_feedback(target_id)
                    else:
                        self._json(404, {"error": "not found"})
                        return
                    after = _store().get_agent(target_id)
                    details = {}
                    if isinstance(result, dict):
                        if isinstance(result.get("result"), dict):
                            details.update({key: result["result"].get(key) for key in ("event_id", "policy_version", "action") if result["result"].get(key) is not None})
                            details["duplicate"] = bool(result.get("duplicate", False))
                        feedback = result.get("feedback")
                        if isinstance(feedback, dict):
                            details.update({key: feedback.get(key) for key in ("feedback_id", "event_id", "status") if feedback.get(key) is not None})
                        if result.get("candidate_id"):
                            details["candidate_id"] = result["candidate_id"]
                    _store().append_audit(user["user_id"], "/".join(path[3:]), target_id, before, after, details)
                else:
                    self._json(404, {"error": "not found"})
                    return
            self._json(status, result)
        except PermissionError as error:
            self._json(403, {"error": str(error)})
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, CodexProviderError) as error:
            self._json(400, {"error": str(error)})
        except Exception:
            self._json(500, {"error": "Workbench operation failed; see local server output."})


def serve(host: str = "127.0.0.1", port: int = 8765) -> None:
    """Start the local Workbench; refusing non-loopback bind addresses is deliberate."""
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("REFLEX Workbench only binds to localhost")
    WORKBENCH_DIR.mkdir(parents=True, exist_ok=True)
    bootstrap = _store().bootstrap_admin()
    if bootstrap:
        print(f"Initial local Workbench administrator: {bootstrap[0]}")
        print(f"One-time access token (save it now): {bootstrap[1]}")
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"REFLEX Workbench is running at http://{host}:{port} (localhost only). Press Ctrl-C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nREFLEX Workbench stopped.")
    finally:
        server.server_close()


__all__ = ["serve", "_profiles", "_create_agent", "_approve", "_score", "_feedback", "_approve_feedback"]
