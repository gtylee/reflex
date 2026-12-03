"""Small local identity and durable record store for REFLEX Workbench.

This is a single-host control plane: SQLite serializes writes across processes.
Bearer tokens are random local secrets; only SHA-256 digests are persisted.
It is not a remote identity provider or production multi-tenant service.
"""

from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterator


ROLES = {"admin", "reviewer", "reader"}


class WorkbenchSecurityStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY, role TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS agents (
                    agent_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, record_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS agents_owner_idx ON agents(owner_id);
                CREATE TABLE IF NOT EXISTS agent_reports (
                    agent_id TEXT PRIMARY KEY, report_json TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS decisions (
                    agent_id TEXT NOT NULL, event_id TEXT NOT NULL, payload_hash TEXT NOT NULL,
                    decision_json TEXT NOT NULL, actor_id TEXT NOT NULL, created_at TEXT NOT NULL,
                    PRIMARY KEY(agent_id, event_id)
                );
                CREATE TABLE IF NOT EXISTS soak_events (
                    event_id TEXT PRIMARY KEY, event_time TEXT NOT NULL,
                    payload_hash TEXT NOT NULL, payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS soak_time_idx ON soak_events(event_time,event_id);
                CREATE TABLE IF NOT EXISTS audit (
                    audit_id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id TEXT NOT NULL,
                    action TEXT NOT NULL, agent_id TEXT, before_version TEXT, after_version TEXT,
                    before_status TEXT, after_status TEXT, created_at TEXT NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}'
                );
            """)

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=20, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=20000")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Serialize state-changing Workbench operations across local workers."""
        db = self.connect()
        db.execute("BEGIN IMMEDIATE")
        previous = getattr(self._local, "db", None)
        self._local.db = db
        try:
            yield db
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        finally:
            self._local.db = previous
            db.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        active = getattr(self._local, "db", None)
        if active is not None:
            yield active
            return
        db = self.connect()
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def _token_hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def bootstrap_admin(self) -> tuple[str, str] | None:
        """Create the first admin once, returning its token for one-time display."""
        with self.transaction() as db:
            if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                return None
            token = secrets.token_urlsafe(32)
            db.execute("INSERT INTO users(user_id,role,token_hash,created_at) VALUES(?,?,?,?)",
                       ("admin", "admin", self._token_hash(token), datetime.now(timezone.utc).isoformat()))
            return "admin", token

    def create_user(self, user_id: str, role: str) -> tuple[dict[str, Any], str]:
        user_id = user_id.strip()
        if not user_id or len(user_id) > 80 or not user_id.replace("-", "").replace("_", "").isalnum():
            raise ValueError("user ID must use letters, numbers, underscore, or hyphen")
        if role not in ROLES:
            raise ValueError("role must be admin, reviewer, or reader")
        token = secrets.token_urlsafe(32)
        created = datetime.now(timezone.utc).isoformat()
        active = getattr(self._local, "db", None)
        if active is not None:
            active.execute("INSERT INTO users(user_id,role,token_hash,created_at) VALUES(?,?,?,?)",
                           (user_id, role, self._token_hash(token), created))
        else:
            with self.transaction() as db:
                db.execute("INSERT INTO users(user_id,role,token_hash,created_at) VALUES(?,?,?,?)",
                           (user_id, role, self._token_hash(token), created))
        return {"user_id": user_id, "role": role, "created_at": created}, token

    def authenticate(self, token: str) -> dict[str, str] | None:
        if not token or len(token) > 200:
            return None
        digest = self._token_hash(token)
        with self.read() as db:
            rows = db.execute("SELECT user_id,role,token_hash FROM users WHERE active=1").fetchall()
        for row in rows:
            if hmac.compare_digest(digest, row["token_hash"]):
                return {"user_id": row["user_id"], "role": row["role"]}
        return None

    def list_users(self) -> list[dict[str, str]]:
        with self.read() as db:
            return [dict(row) for row in db.execute(
                "SELECT user_id,role,created_at FROM users WHERE active=1 ORDER BY user_id")]

    def save_agent(self, agent_id: str, owner_id: str, record: dict[str, Any], report: Any = None) -> None:
        with self.read() as db:
            db.execute("INSERT INTO agents(agent_id,owner_id,record_json,updated_at) VALUES(?,?,?,?) "
                       "ON CONFLICT(agent_id) DO UPDATE SET owner_id=excluded.owner_id, "
                       "record_json=excluded.record_json, updated_at=excluded.updated_at",
                       (agent_id, owner_id, json.dumps(record, sort_keys=True, default=str),
                        datetime.now(timezone.utc).isoformat()))
            if report is not None:
                db.execute("INSERT INTO agent_reports(agent_id,report_json,updated_at) VALUES(?,?,?) "
                           "ON CONFLICT(agent_id) DO UPDATE SET report_json=excluded.report_json,updated_at=excluded.updated_at",
                           (agent_id, json.dumps(report, sort_keys=True, default=str), datetime.now(timezone.utc).isoformat()))

    def get_agent(self, agent_id: str) -> dict[str, Any] | None:
        with self.read() as db:
            row = db.execute("SELECT a.record_json,r.report_json FROM agents a LEFT JOIN agent_reports r USING(agent_id) WHERE a.agent_id=?",
                             (agent_id,)).fetchone()
        if not row:
            return None
        record = json.loads(row["record_json"])
        if row["report_json"]:
            record["report"] = json.loads(row["report_json"])
        return record

    def list_agents(self, user: dict[str, str]) -> list[dict[str, Any]]:
        with self.read() as db:
            if user["role"] == "admin":
                rows = db.execute("SELECT record_json FROM agents ORDER BY updated_at DESC").fetchall()
            else:
                rows = db.execute("SELECT record_json FROM agents WHERE owner_id=? ORDER BY updated_at DESC",
                                  (user["user_id"],)).fetchall()
        return [json.loads(row["record_json"]) for row in rows]

    def audit_history(self, agent_id: str) -> list[dict[str, Any]]:
        with self.read() as db:
            rows = db.execute("SELECT actor_id,action,before_version,after_version,before_status,after_status,created_at,details_json "
                              "FROM audit WHERE agent_id=? ORDER BY audit_id", (agent_id,)).fetchall()
        return [{**dict(row), "details": json.loads(row["details_json"])} for row in rows]

    def append_audit(self, actor: str, action: str, agent_id: str | None = None,
                     before: dict[str, Any] | None = None, after: dict[str, Any] | None = None,
                     details: dict[str, Any] | None = None) -> None:
        with self.read() as db:
            db.execute("INSERT INTO audit(actor_id,action,agent_id,before_version,after_version,before_status,after_status,created_at,details_json) "
                       "VALUES(?,?,?,?,?,?,?,?,?)", (actor, action, agent_id,
                       before.get("version") if before else None, after.get("version") if after else None,
                       before.get("status") if before else None, after.get("status") if after else None,
                       datetime.now(timezone.utc).isoformat(), json.dumps(details or {}, sort_keys=True)))

    def score_once(self, agent_id: str, event_id: str, payload_hash: str, decision: dict[str, Any], actor: str):
        active = getattr(self._local, "db", None)
        if active is not None:
            return self._score_once(active, agent_id, event_id, payload_hash, decision, actor)
        with self.transaction() as db:
            return self._score_once(db, agent_id, event_id, payload_hash, decision, actor)

    @staticmethod
    def _score_once(db, agent_id: str, event_id: str, payload_hash: str, decision: dict[str, Any], actor: str):
        row = db.execute("SELECT payload_hash,decision_json FROM decisions WHERE agent_id=? AND event_id=?",
                         (agent_id, event_id)).fetchone()
        if row:
            if row["payload_hash"] != payload_hash:
                raise ValueError("event ID already scored with different contents")
            return json.loads(row["decision_json"]), False
        db.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?)",
                   (agent_id, event_id, payload_hash, json.dumps(decision, sort_keys=True, default=str), actor,
                    datetime.now(timezone.utc).isoformat()))
        return decision, True

    def get_decision(self, agent_id: str, event_id: str, payload_hash: str):
        with self.read() as db:
            row = db.execute("SELECT payload_hash,decision_json FROM decisions WHERE agent_id=? AND event_id=?",
                             (agent_id, event_id)).fetchone()
        if not row:
            return None
        if row["payload_hash"] != payload_hash:
            raise ValueError("event ID already scored with different contents")
        return json.loads(row["decision_json"])

    def add_soak_batch(self, rows: list[dict[str, Any]]) -> tuple[int, int]:
        inserted = duplicates = 0
        with self.transaction() as db:
            for row in rows:
                prior = db.execute("SELECT payload_hash FROM soak_events WHERE event_id=?",
                                   (row["event_id"],)).fetchone()
                if prior:
                    if prior["payload_hash"] != row["payload_hash"]:
                        raise ValueError("soak event ID reused with changed payload")
                    duplicates += 1
                    continue
                db.execute("INSERT INTO soak_events VALUES(?,?,?,?)", (
                    row["event_id"], row["event_time"], row["payload_hash"], row["payload_json"]))
                inserted += 1
        return inserted, duplicates
