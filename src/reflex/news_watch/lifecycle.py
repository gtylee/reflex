"""Review and approval lifecycle for the portfolio news watcher.

The chat model can describe an intent, but it cannot add functions or code.
The only executable component is the existing, registered news lens. Approval
stages it for local shadow polling; polling has no action executor.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from reflex.chat_providers import CodexCliChat
from reflex.contracts.reactions import ReactionDefinition
from reflex.core.storage import EventStore, StateStore

from .brief import write_brief
from .lens import PORTFOLIO_STATE, Portfolio, assess, definition, news_functions
from .source import fetch_feeds

REACTION_PREFIX = "news-reaction:"
FEEDBACK_PREFIX = "news-feedback:"


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    function_ref: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=500)
    review_only: bool


class CorrectionIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    condition: str
    exact_headline: str = Field(min_length=1, max_length=500)
    decision: str
    summary: str = Field(min_length=1, max_length=500)


def _parse_model_json(text: str, model: type[BaseModel]):
    """Extract one JSON object and validate it against a closed schema."""
    try:
        start, end = text.index("{"), text.rindex("}") + 1
        return model.model_validate_json(text[start:end])
    except (ValueError, ValidationError) as error:
        raise ValueError("chat reply did not match the required typed proposal") from error


def propose(portfolio: Portfolio, out: Path, goal: str, provider: str = "codex", chat=None) -> dict:
    """Ask once for an intent summary; bind the result to an existing function."""
    if not goal.strip() or len(goal) > 1500:
        raise ValueError("goal must contain 1 to 1500 characters")
    normalized_goal = goal.casefold()
    if any(term in normalized_goal for term in ("place trade", "execute trade", "buy shares", "sell shares",
                                                 "publish", "send email", "transfer money", "place order")):
        raise ValueError("unsupported goal: this Builder only stages local human-review queues")
    if not any(term in normalized_goal for term in ("news", "headline", "issuer", "factor", "portfolio",
                                                    "market", "catalyst", "holding", "exposure")):
        raise ValueError("unsupported goal: describe portfolio-relevant finance news to review")
    provider_name = provider
    chat = chat or (CodexCliChat(max_calls=1) if provider == "codex" else None)
    if chat is None:
        raise ValueError("provider must be codex or a supplied chat test double")
    allowed = news_functions()[0].ref.ref
    prompt = (
        "Return one JSON object with fields function_ref, summary, review_only. "
        "You may select only the registered REFLEX function listed below. "
        "Do not invent rules, functions, code, actions, or claims of accuracy. "
        "Set review_only to true. Describe how the requested goal maps to this function.\n"
        f"Registered function: {allowed} (deterministic issuer/factor matching from the local portfolio config)\n"
        f"Goal: {goal}"
    )
    reply = chat.reply([{"role": "user", "content": prompt}])
    intent = _parse_model_json(reply, Intent)
    if intent.function_ref != allowed or intent.review_only is not True:
        raise ValueError("unsupported goal: proposal must use the registered review-only news lens")
    base = definition(portfolio)
    records = [v for k, v in _knowledge(out).items() if k.startswith(REACTION_PREFIX)]
    version = f"{max((int(x['version'].removeprefix('v')) for x in records), default=0) + 1}"
    reaction = base.model_copy(update={"version": f"builder-v{version}"})
    candidate_id = f"reaction-{uuid4().hex[:12]}"
    record = {"candidate_id": candidate_id, "status": "staged", "goal": goal,
              "summary": intent.summary, "function_ref": allowed,
              "portfolio_sha256": portfolio.fingerprint, "version": f"v{version}",
              "reaction": reaction.model_dump(mode="json"), "provider": provider_name,
              "created_at": datetime.now(timezone.utc).isoformat(), "review_only": True}
    if hasattr(chat, "provider_metadata"):
        record["provider_metadata"] = chat.provider_metadata()
    _set(out, "knowledge", REACTION_PREFIX + candidate_id, record, "stage typed news Reaction proposal")
    return record


def _knowledge(out: Path) -> dict[str, Any]:
    with closing(StateStore(out / "state.sqlite")) as state:
        return state.snapshot("knowledge")


def _set(out: Path, namespace: str, key: str, value: Any, reason: str) -> None:
    with closing(StateStore(out / "state.sqlite")) as state:
        state.set(namespace, key, value, reason)


def get_reaction(out: Path, candidate_id: str) -> dict:
    record = _knowledge(out).get(REACTION_PREFIX + candidate_id)
    if not record:
        raise ValueError(f"unknown Reaction candidate {candidate_id}")
    return record


def preview(portfolio: Portfolio, out: Path, candidate_id: str, limit: int = 100) -> dict:
    """Replay the candidate's fixed lens against stored articles, without writes."""
    record = get_reaction(out, candidate_id)
    if portfolio.fingerprint != record["portfolio_sha256"]:
        raise ValueError("candidate portfolio differs; propose a new version first")
    with closing(EventStore(out / "events.duckdb")) as ledger:
        events = ledger.native_events(limit=limit)
        snapshot = {PORTFOLIO_STATE: portfolio.model_dump(),
                    "knowledge:news-watch-knowledge": _knowledge(out).get("news-watch-knowledge", {"corrections": []})}
        findings = [(e, result) for e in events for result in assess(e, snapshot)]
    sample = [{"event_id": e.event_id, "published": e.event_time.isoformat(),
               "headline": e.payload["headline"], "url": e.provenance["source_url"],
               "review": f.payload["review"], "category": f.payload["category"],
               "priority": f.payload["priority"], "positions": f.payload["positions"]}
              for e, f in findings[:12]]
    return {"candidate_id": candidate_id, "events_replayed": len(events),
            "matched": len(findings), "review_findings": sum(f.payload["review"] for _, f in findings),
            "examples": sample,
            "limitation": "Feed matches are not expert labels or outcomes; this replay does not establish precision, recall, or predictive value."}


def approve(portfolio: Portfolio, out: Path, candidate_id: str) -> dict:
    record = get_reaction(out, candidate_id)
    if record["status"] != "staged":
        raise ValueError(f"only staged candidates can be approved (current: {record['status']})")
    if record["portfolio_sha256"] != portfolio.fingerprint:
        raise ValueError("portfolio changed since preview; stage and review a new candidate")
    record["status"] = "shadow"
    record["approved_at"] = datetime.now(timezone.utc).isoformat()
    _set(out, "knowledge", REACTION_PREFIX + candidate_id, record, "human approved local shadow polling")
    _set(out, "knowledge", "news-reaction-active", {"candidate_id": candidate_id},
         "select approved Reaction for shadow polling")
    return record


def poll(portfolio: Portfolio, out: Path, candidate_id: str, mcp_dir: Path,
         sources: list[str], limit: int = 5, hours: int = 48, top: int = 8) -> dict:
    """Fetch bounded feeds and run the approved Reaction locally; never calls chat."""
    record = get_reaction(out, candidate_id)
    active = _knowledge(out).get("news-reaction-active", {}).get("candidate_id")
    if record["status"] != "shadow" or active != candidate_id:
        raise ValueError("poll requires the explicitly approved active shadow Reaction")
    if record["portfolio_sha256"] != portfolio.fingerprint:
        raise ValueError("portfolio changed; approve a new Reaction version before polling")
    with closing(EventStore(out / "events.duckdb")) as ledger:
        native_before = ledger.count_native_events()
    feeds = __import__("asyncio").run(fetch_feeds(mcp_dir, sources, limit))
    # The existing runner uses the same registered deterministic lens. Version the
    # Reaction identity for lineage; observations remain review-only and local.
    reaction = ReactionDefinition.model_validate(record["reaction"])
    target, current = write_brief(portfolio, feeds, out, datetime.now(timezone.utc), hours, top,
                                  reaction_override=reaction)
    with closing(EventStore(out / "events.duckdb")) as ledger:
        count = ledger.count_events()
        native_after = ledger.count_native_events()
    return {"candidate_id": candidate_id, "current_feed_data": current,
            "ledger_events": count, "new_native_events": native_after - native_before,
            "brief": str(target), "llm_calls": 0,
            "sources": sources, "limit_per_source": limit}


def propose_correction(out: Path, candidate_id: str, event_id: str, context: str,
                       provider: str = "codex", chat=None,
                       valid_from: str = "", valid_until: str = "") -> dict:
    """Turn a correction into a bounded exact-headline candidate, never a rule."""
    if not context.strip() or len(context) > 1000:
        raise ValueError("review context must contain 1 to 1000 characters")
    with closing(EventStore(out / "events.duckdb")) as ledger:
        event = next((e for e in ledger.native_events() if e.event_id == event_id), None)
    if event is None:
        raise ValueError("correction evidence event is not in the local ledger")
    chat = chat or (CodexCliChat(max_calls=1) if provider == "codex" else None)
    if chat is None:
        raise ValueError("provider must be codex or a supplied chat test double")
    prompt = ("Return JSON fields condition, exact_headline, decision, summary. "
              "Only allowed values: condition=exact_headline; decision=suppress_review. "
              "Do not generalize to other stories or create code.\n"
              f"Evidence headline: {event.payload['headline']}\nReviewer context: {context}")
    intent = _parse_model_json(chat.reply([{"role": "user", "content": prompt}]), CorrectionIntent)
    if (intent.condition != "exact_headline" or intent.decision != "suppress_review" or
            intent.exact_headline != event.payload["headline"]):
        raise ValueError("unsupported correction: only suppression of this exact evidenced headline is allowed")
    if not valid_from:
        valid_from = event.event_time.date().isoformat()
    if not valid_until:
        valid_until = valid_from
    try:
        if datetime.fromisoformat(valid_from) > datetime.fromisoformat(valid_until):
            raise ValueError("valid_from must be on or before valid_until")
    except ValueError as error:
        raise ValueError("correction validity must use ordered ISO dates") from error
    feedback_id = f"feedback-{uuid4().hex[:12]}"
    record = {"feedback_id": feedback_id, "status": "proposed", "candidate_id": candidate_id,
              "event_id": event_id, "evidence_url": event.provenance["source_url"],
              "exact_headline": intent.exact_headline, "condition": intent.condition,
              "decision": intent.decision, "summary": intent.summary, "reviewer_context": context,
              "scope": {"portfolio_sha256": get_reaction(out, candidate_id)["portfolio_sha256"]},
              "valid_from": valid_from, "valid_until": valid_until}
    if hasattr(chat, "provider_metadata"):
        record["provider_metadata"] = chat.provider_metadata()
    _set(out, "knowledge", FEEDBACK_PREFIX + feedback_id, record, "stage evidence-linked reviewer correction")
    return record


def correction_replay(portfolio: Portfolio, out: Path, feedback_id: str) -> dict:
    record = _get_feedback(out, feedback_id)
    if record["status"] != "proposed":
        raise ValueError("only proposed feedback can be replayed")
    if record["scope"]["portfolio_sha256"] != portfolio.fingerprint:
        raise ValueError("feedback belongs to a different portfolio")
    with closing(EventStore(out / "events.duckdb")) as ledger:
        events = ledger.native_events()
    affected = [e for e in events if e.payload["headline"] == record["exact_headline"]
                and record["valid_from"] <= e.event_time.date().isoformat() <= record["valid_until"]]
    before = [o for e in affected for o in assess(e, {PORTFOLIO_STATE: portfolio.model_dump()})]
    record["replay"] = {"affected_events": len(affected),
                        "would_suppress_review_findings": sum(o.payload["review"] for o in before),
                        "event_ids": [e.event_id for e in affected]}
    return record


def approve_correction(portfolio: Portfolio, out: Path, feedback_id: str) -> dict:
    record = correction_replay(portfolio, out, feedback_id)
    if not record["replay"]["affected_events"]:
        raise ValueError("feedback replay affected no evidenced events")
    record["status"] = "approved"
    record["approved_at"] = datetime.now(timezone.utc).isoformat()
    existing = _knowledge(out).get("news-watch-knowledge", {"corrections": []})
    existing = {**existing, "corrections": [*existing.get("corrections", []), record]}
    _set(out, "knowledge", "news-watch-knowledge", existing, "human approved scoped reviewer knowledge")
    _set(out, "knowledge", FEEDBACK_PREFIX + feedback_id, record, "human approved replayed reviewer correction")
    active = _knowledge(out).get("news-reaction-active", {}).get("candidate_id")
    if active:
        reaction_record = get_reaction(out, active)
        reaction = ReactionDefinition.model_validate(reaction_record["reaction"])
        current = int(reaction_record["version"].removeprefix("v"))
        next_version = f"v{current + 1}"
        reaction_record["version"] = next_version
        reaction_record["reaction"] = reaction.model_copy(update={"version": f"builder-{next_version}"}).model_dump(mode="json")
        reaction_record["knowledge_revision"] = len(existing["corrections"])
        _set(out, "knowledge", REACTION_PREFIX + active, reaction_record,
             "version shadow Reaction after approved reviewer knowledge")
    return record


def reject_correction(out: Path, feedback_id: str) -> dict:
    """Close an unapproved correction candidate without activating its knowledge."""
    record = _get_feedback(out, feedback_id)
    if record["status"] not in {"proposed", "replayed_pending_approval"}:
        raise ValueError("only an unapproved correction can be rejected")
    record["status"] = "rejected"
    record["rejected_at"] = datetime.now(timezone.utc).isoformat()
    _set(out, "knowledge", FEEDBACK_PREFIX + feedback_id, record,
         "human rejected reviewer correction candidate")
    return record


def _get_feedback(out: Path, feedback_id: str) -> dict:
    record = _knowledge(out).get(FEEDBACK_PREFIX + feedback_id)
    if not record:
        raise ValueError(f"unknown feedback candidate {feedback_id}")
    return record
