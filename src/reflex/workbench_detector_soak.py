"""Measure approved deterministic Workbench detectors on saved local evidence.

This is deliberately separate from ``workbench-soak``: that command measures
SQLite storage contention, while this one invokes registered lenses and stores
their input, finding, and replay decision in fresh temporary ledgers.
"""

from __future__ import annotations

from hashlib import sha256
import json
import multiprocessing
import os
from pathlib import Path
import resource
import shutil
import statistics
import tempfile
from contextlib import closing
from time import perf_counter
from typing import Any

from .builder import BuilderSession, DeterministicChat
from .builder_datasets import DatasetBuilderSession
from .core.models.events import NativeEvent, ObservationEvent
from .core.storage import EventStore
from .contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from .news_watch import lifecycle
from .news_watch.lens import KNOWLEDGE_STATE, PORTFOLIO_STATE, Portfolio, news_functions
from .registry import FunctionRegistry
from .workbench_security import WorkbenchSecurityStore

ROOT = Path(__file__).resolve().parents[2]
PAYMENT = ROOT / "examples/reflex-builder/conversational/payment-events.jsonl"
NEWS_LEDGER = ROOT / ".reflex-news-watch/events.duckdb"
PORTFOLIO = ROOT / "examples/news-watch/portfolio.json"
TAXI = ROOT / ".reflex-nab/source/data/realKnownCause/nyc_taxi.csv"


def _json(value: Any) -> Any:
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def _rss_bytes() -> int:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak if os.uname().sysname == "Darwin" else peak * 1024)


def _source_hash(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _scoring_inputs(profile: str, folder: Path):
    """Return an approved Reaction, source events, and a scoring callable."""
    if profile in {"payment", "builder-news"}:
        source = PAYMENT if profile == "payment" else ROOT / "examples/reflex-builder/conversational/news-events.jsonl"
        rows = [json.loads(line) for line in source.read_text().splitlines() if line.strip()]
        session = BuilderSession(DeterministicChat())
        session.load_jsonl(source)
        session.propose(domain="payment-exception" if profile == "payment" else "portfolio-news",
                        goal="Review unusual payment or portfolio news events",
                        rationale="Compare historical events and route unusual evidence to a human reviewer",
                        source_field="amount" if profile == "payment" else "portfolio_overlap",
                        review_rate=.1)
        session.approve(folder / "approved.json")
        reaction = session.reaction()
        registry = session.function_registry()
        bound = registry.bind(reaction)
        spec = next(iter(bound.values()))
        events = [NativeEvent.model_validate(row) for row in rows]
        return source, reaction, events, lambda event: list(spec.function(event, {}))

    if profile == "taxi":
        session = DatasetBuilderSession.load("nyc-taxi", TAXI, DeterministicChat())
        session.propose(goal="Review unusual taxi demand for a human analyst",
                        rationale="Large changes may reflect service disruption or data quality issues",
                        review_rate=.01)
        session.approve(folder / "approved.json")
        function_ref = FunctionRef(function_id="reflex.builder.nyc-taxi", version=str(session.version), kind="lens")
        reaction = ReactionDefinition(reaction_id="reflex.builder.nyc-taxi", version=str(session.version),
            subscriptions=("nyc_taxi.passengers",),
            nodes=(ReactionNode(node_id="review", function=function_ref,
                                accepts_event_types=("nyc_taxi.passengers",)),))
        rows = session.holdout_rows
        events = [NativeEvent(event_id=f"taxi-{row[3][0]}", event_type="nyc_taxi.passengers",
                              event_time=row[1], entity_ids=(row[3][0],), attributes=row[2],
                              source=".reflex-nab/source/data/realKnownCause/nyc_taxi.csv",
                              provenance={"evidence_ids": list(row[3])}) for row in rows]
        features_by_id = {event.event_id: row[0] for event, row in zip(events, rows)}
        def review(event, _state):
            result = session.score_new(features_by_id[event.event_id])
            alert = bool(result.get("is_anomaly", result.get("review", False)))
            return [ObservationEvent(event_id=f"observation-{event.event_id}",
                event_type="observation.builder_review", event_time=event.event_time,
                entity_ids=event.entity_ids, source="reflex-builder:reflex.builder.nyc-taxi",
                parent_event_ids=(event.event_id,), causation_id=event.event_id,
                lens_id=function_ref.function_id, lens_version=function_ref.version,
                subject=event.event_id, payload={"value": result, "action": "review" if alert else "record",
                                                 "external_action_enabled": False})]
        registry = FunctionRegistry()
        registry.register(function_ref, review, description="Approved deterministic NYC taxi review lens",
                          provider="reflex.builder", provider_version="1")
        spec = registry.bind(reaction)[function_ref.ref]
        return TAXI, reaction, events, lambda event: list(spec.function(event, {}))

    if profile == "news":
        if not NEWS_LEDGER.is_file():
            raise FileNotFoundError(f"saved local finance news ledger is missing: {NEWS_LEDGER}")
        out = folder / "news-lifecycle"
        out.mkdir(parents=True)
        source_copy = out / "events.duckdb"
        shutil.copy2(NEWS_LEDGER, source_copy)
        portfolio = Portfolio.model_validate_json(PORTFOLIO.read_text())
        # A fixed test double proposes only the already registered deterministic lens.
        class FixedProposal:
            def reply(self, _messages):
                return json.dumps({"function_ref": news_functions()[0].ref.ref,
                                   "summary": "Use the registered local portfolio exposure lens.",
                                   "review_only": True})

        candidate = lifecycle.propose(portfolio, out, "Review finance news relevant to the portfolio",
                                      provider="deterministic", chat=FixedProposal())
        lifecycle.preview(portfolio, out, candidate["candidate_id"])
        approved = lifecycle.approve(portfolio, out, candidate["candidate_id"])
        reaction = approved["reaction"]
        ledger = EventStore(source_copy)
        try:
            events = ledger.native_events(limit=100_000)
        finally:
            ledger.close()
        registered = news_functions()[0]
        registry = FunctionRegistry()
        registry.register_many(news_functions())
        bound = registry.bind(ReactionDefinition.model_validate(reaction))
        spec = bound[registered.ref.ref]
        snapshot = {PORTFOLIO_STATE: portfolio.model_dump(mode="json"),
                    KNOWLEDGE_STATE: {"corrections": []}}
        return NEWS_LEDGER, reaction, events, lambda event: list(spec.function(event, snapshot))
    raise ValueError(f"unknown profile {profile!r}")


def run_profile(profile: str) -> dict[str, Any]:
    """Fit and explicitly approve one saved-data profile, then score and replay it."""
    with tempfile.TemporaryDirectory(prefix=f"reflex-detector-{profile}-") as temporary:
        folder = Path(temporary)
        source, reaction, inputs, score = _scoring_inputs(profile, folder)
        source_path = Path(source)
        source_hash = _source_hash(source_path)
        decisions = WorkbenchSecurityStore(folder / "decisions.sqlite")
        ledger = EventStore(folder / "evidence.duckdb")
        latencies: list[float] = []
        finding_events: list[ObservationEvent] = []
        alert_count = 0
        failures: list[str] = []
        started = perf_counter()
        for item in inputs:
            event = item
            try:
                tick = perf_counter()
                findings = score(event)
                is_alert = any(bool(f.payload.get("review", f.payload.get("value", {}).get("is_anomaly", False)))
                               for f in findings)
                elapsed = perf_counter() - tick
                latencies.append(elapsed)
                alert_count += int(is_alert)
                finding_events.extend(findings)
                event_payload = event.model_dump(mode="json")
                event_hash = sha256(json.dumps(event_payload, sort_keys=True).encode()).hexdigest()
                decision = {"profile": profile, "reaction": _json(reaction),
                            "source_event_id": event.event_id, "source_hash": event_hash,
                            "findings": [_json(f) for f in findings], "review": is_alert}
                decisions.score_once(profile, event.event_id, event_hash, decision, "detector-soak")
                ledger.add_events([event, *findings])
            except Exception as error:
                failures.append(f"{event.event_id}: {type(error).__name__}: {error}")
        scoring_seconds = perf_counter() - started
        ledger.close()
        reopened = EventStore(folder / "evidence.duckdb")
        try:
            persisted_inputs = reopened.native_events(limit=100_000)
            persisted_events = reopened.count_events()
        finally:
            reopened.close()
        # Reopening the decision DB verifies restart continuity; exact duplicate
        # submissions must return the original row without adding a second one.
        recovered = WorkbenchSecurityStore(folder / "decisions.sqlite")
        replay_matches = 0
        replay_conflicts = 0
        for item in inputs:
            event = item
            payload = event.model_dump(mode="json")
            payload_hash = sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
            before = recovered.get_decision(profile, event.event_id, payload_hash)
            if before is not None:
                replay_matches += 1
                try:
                    _, inserted = recovered.score_once(profile, event.event_id, payload_hash, before, "replay")
                    replay_conflicts += int(inserted)
                except ValueError:
                    replay_conflicts += 1
        with closing(recovered.connect()) as database:
            decision_rows = database.execute(
                "SELECT event_id,payload_hash,decision_json FROM decisions WHERE agent_id=? ORDER BY event_id",
                (profile,)).fetchall()
        decision_digest = sha256("\n".join(
            f"{row['event_id']}:{row['payload_hash']}:{row['decision_json']}" for row in decision_rows
        ).encode()).hexdigest()
        evidence_digest = sha256("\n".join(
            json.dumps(event.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
            for event in [*persisted_inputs, *finding_events]
        ).encode()).hexdigest()
        reaction_digest = sha256(json.dumps(_json(reaction), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        p95 = sorted(latencies)[min(len(latencies) - 1, int(.95 * (len(latencies) - 1)))] if latencies else 0
        return {"profile": profile, "source": str(source_path.relative_to(ROOT)) if source_path.is_relative_to(ROOT) else str(source_path),
                "source_sha256": source_hash, "source_rows": len(inputs), "events_scored": len(latencies),
                "approved": True, "reaction": _json(reaction), "reaction_sha256": reaction_digest,
                "decision_sha256": decision_digest, "evidence_sha256": evidence_digest,
                "review_cases": alert_count,
                "review_yield": round(alert_count / len(latencies), 6) if latencies else None,
                "end_to_end_events_per_second": round(len(latencies) / scoring_seconds, 2) if scoring_seconds else None,
                "latency_ms_mean": round(statistics.mean(latencies) * 1000, 4) if latencies else None,
                "latency_ms_p95": round(p95 * 1000, 4), "peak_rss_bytes": _rss_bytes(),
                "persisted_source_events_after_restart": len(persisted_inputs),
                "persisted_ledger_events_after_restart": persisted_events,
                "duplicate_replay_matches": replay_matches, "duplicate_replay_insertions": replay_conflicts,
                "errors": failures, "score_and_store_seconds": round(scoring_seconds, 5),
                "limitations": "Review yield is a detector output, not accuracy. Payment/news Builder rows are synthetic; taxi NAB windows are not point labels; saved-news matches are not expert adjudications."}


def run_detector_soak(profiles: tuple[str, ...] = ("payment", "news", "taxi")) -> dict[str, Any]:
    # A fresh process per profile gives each resident-memory high-water mark a
    # meaningful profile scope instead of carrying prior profiles' peak usage.
    context = multiprocessing.get_context("spawn")
    results = []
    for profile in profiles:
        output = context.Queue()
        process = context.Process(target=_profile_worker, args=(profile, output))
        process.start()
        process.join(180)
        if process.is_alive():
            process.terminate()
            process.join(5)
            results.append({"profile": profile, "errors": ["profile exceeded 180 seconds"]})
            continue
        try:
            result = output.get(timeout=2)
        except Exception as error:
            result = {"profile": profile, "errors": [f"worker returned no result: {error}"]}
        if process.exitcode:
            result.setdefault("errors", []).append(f"worker exited with code {process.exitcode}")
        results.append(result)
    return {"run_type": "approved deterministic detector scoring and evidence persistence",
            "external_actions": False, "llm_calls_during_scoring": 0,
            "profiles": results, "errors": [error for result in results for error in result["errors"]],
            "scope": "saved local inputs; fresh temporary ledgers; explicit approval; exact replay after reopen"}


def _profile_worker(profile: str, output) -> None:
    try:
        output.put(run_profile(profile))
    except Exception as error:
        output.put({"profile": profile, "errors": [f"{type(error).__name__}: {error}"]})


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="reflex workbench-detector-soak",
                                     description="Score approved deterministic lenses on saved local events")
    parser.add_argument("--profiles", nargs="+", choices=("payment", "builder-news", "news", "taxi"),
                        default=("payment", "news", "taxi"))
    args = parser.parse_args(argv)
    result = run_detector_soak(tuple(args.profiles))
    print(json.dumps(result, indent=2, default=str))
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
