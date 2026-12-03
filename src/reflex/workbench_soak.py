"""Bounded two-worker concurrent-ingestion/replay soak over saved sample rows."""

from __future__ import annotations

from hashlib import sha256
from contextlib import closing
import json
import multiprocessing
import os
from pathlib import Path
import queue
import resource
import tempfile
from time import monotonic
from datetime import datetime, timedelta
from typing import Any

import duckdb

from .workbench_security import WorkbenchSecurityStore

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOURCE = ROOT / "examples" / "reflex-builder" / "conversational" / "payment-events.jsonl"


def _worker(database: str, rows: list[dict[str, Any]], number: int, seconds: float, results) -> None:
    started = monotonic()
    inserted = duplicates = 0
    try:
        store = WorkbenchSecurityStore(database)
        first_pass = True
        while first_pass or monotonic() - started < seconds:
            for start in range(0, len(rows), 250):
                added, replayed = store.add_soak_batch(rows[start:start + 250])
                inserted += added
                duplicates += replayed
            first_pass = False
        results.put({"worker": number, "inserted": inserted, "duplicates": duplicates,
                     "seconds": round(monotonic() - started, 4),
                     "max_rss_raw": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss})
    except Exception as error:  # Surface child errors to the parent summary.
        results.put({"worker": number, "error": f"{type(error).__name__}: {error}"})
        raise


def run_soak(events: int = 5000, workers: int = 2, source: str | Path = DEFAULT_SOURCE,
             seconds: float = 5.0) -> dict[str, Any]:
    """Replay a bounded saved sample through two independent SQLite workers."""
    if workers != 2:
        raise ValueError("the acceptance soak uses exactly two independent workers")
    if not 1 <= events <= 100_000:
        raise ValueError("events must be between 1 and 100000")
    if not 0 <= seconds <= 60:
        raise ValueError("seconds must be between 0 and 60")
    source_path = Path(source)
    if not source_path.is_file():
        raise ValueError(f"saved sample not found: {source_path}")
    if source_path.suffix.casefold() == ".duckdb":
        read_only = duckdb.connect(str(source_path), read_only=True)
        try:
            raw_rows = read_only.execute("SELECT event_id,event_time,event_type,attributes,payload,source FROM events "
                                         "WHERE event_kind='native' ORDER BY event_time,event_id").fetchall()
        finally:
            read_only.close()
        templates = [{"event_id": row[0], "event_time": row[1].isoformat(), "event_type": row[2],
                      "attributes": json.loads(str(row[3] or "{}")), "payload": json.loads(str(row[4] or "{}")),
                      "source": row[5]} for row in raw_rows]
    else:
        templates = [json.loads(line) for line in source_path.read_text().splitlines() if line.strip()]
    if not templates:
        raise ValueError("saved sample has no events")
    source_hash = sha256(source_path.read_bytes()).hexdigest()
    rows = []
    for index in range(events):
        template = templates[index % len(templates)]
        at = datetime.fromisoformat(str(template["event_time"]).replace("Z", "+00:00"))
        at += timedelta(days=index // len(templates))
        payload = {"event_id": f"soak-{index:010d}", "event_type": template["event_type"],
                   "event_time": at.isoformat(), "source_event_id": template["event_id"],
                   "attributes": template.get("attributes", {}),
                   "source_payload": template.get("payload", {}), "source": template.get("source", "saved-sample")}
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        rows.append({"event_id": payload["event_id"], "event_time": payload["event_time"],
                     "payload_hash": sha256(encoded.encode()).hexdigest(), "payload_json": encoded})

    context = multiprocessing.get_context("spawn")
    with tempfile.TemporaryDirectory(prefix="reflex-workbench-soak-") as folder:
        database = str(Path(folder) / "soak.sqlite")
        WorkbenchSecurityStore(database)  # Initialize schema before workers open it.
        results = context.Queue()
        processes = [context.Process(target=_worker, args=(database, rows, worker, seconds, results)) for worker in range(workers)]
        wall_start = monotonic()
        for process in processes:
            process.start()
        for process in processes:
            process.join(120)
            if process.is_alive():
                process.terminate()
                process.join(5)
                raise TimeoutError("soak worker exceeded 120 seconds")
        wall_seconds = monotonic() - wall_start
        worker_results = []
        for _ in processes:
            try:
                worker_results.append(results.get(timeout=2))
            except queue.Empty:
                worker_results.append({"error": "worker result missing"})
        errors = [item.get("error") for item in worker_results if item.get("error")]
        errors.extend(f"worker {p.pid} exit {p.exitcode}" for p in processes if p.exitcode != 0)

        # A fresh connection verifies persisted rows after all writer processes exit.
        store = WorkbenchSecurityStore(database)
        with closing(store.connect()) as db:
            records = db.execute("SELECT event_id,event_time,payload_hash FROM soak_events ORDER BY event_time,event_id").fetchall()
        replay_start = monotonic()
        replay_digest = sha256("\n".join(f"{r['event_id']}:{r['payload_hash']}" for r in records).encode()).hexdigest()
        replay_seconds = monotonic() - replay_start
        inserted_total = sum(item.get("inserted", 0) for item in worker_results)
        duplicate_total = sum(item.get("duplicates", 0) for item in worker_results)
        complete = len(records) == events
        return {
            "source": str(source_path.relative_to(ROOT)) if source_path.is_relative_to(ROOT) else str(source_path),
            "source_sha256": source_hash,
            "source_rows_available": len(templates),
            "synthetic_rows_requested": events,
            "minimum_worker_soak_seconds": seconds,
            "workers": worker_results,
            "accepted_unique_events": len(records),
            "worker_insert_count": inserted_total,
            "duplicate_replays": duplicate_total,
            "errors": errors,
            "ingestion_events_per_second": round(len(records) / wall_seconds, 2) if wall_seconds else None,
            "duplicate_attempts_per_second": round(duplicate_total / wall_seconds, 2) if wall_seconds else None,
            "ingestion_wall_seconds": round(wall_seconds, 4),
            "replay_rows": len(records),
            "replay_seconds": round(replay_seconds, 5),
            "replay_sha256": replay_digest,
            "restart_continuity": complete,
            "rss_unit": "bytes" if os.uname().sysname == "Darwin" else "KiB",
            "scope": ("two local SQLite workers; synthetic copies derived from saved read-only DuckDB events"
                      if source_path.suffix.casefold() == ".duckdb" else
                      "two local SQLite workers; synthetic rows copied from a saved JSONL sample") + "; no network or external actions",
        }


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="reflex workbench-soak", description="Bounded two-worker saved-sample soak")
    parser.add_argument("--events", type=int, default=5000)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--seconds", type=float, default=5.0, help="minimum worker run time, at most 60 seconds")
    args = parser.parse_args(argv)
    result = run_soak(args.events, args.workers, args.source, args.seconds)
    print(json.dumps(result, indent=2))
    return 1 if result["errors"] or not result["restart_continuity"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
