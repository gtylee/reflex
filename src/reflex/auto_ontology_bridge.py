"""Optional NVIDIA Auto Ontology metadata bridge for the REFLEX Builder.

This integration imports the pinned NVIDIA package lazily. REFLEX's reusable
core remains independent of Auto Ontology. The demonstration uses NVIDIA's
real SQLite schema extractor, then validates a separately authored business
ontology against the extracted tables, columns, and foreign keys.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import importlib
from importlib import metadata as package_metadata
import json
import re
import sqlite3
import statistics
from pathlib import Path
import subprocess
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from reflex.contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from reflex.core.models.events import NativeEvent, ObservationEvent, stable_id
from reflex.core.storage import EventStore, StateStore
from reflex.registry import FunctionRegistry
from reflex.runtime import ReactionRuntime

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples/reflex-builder/auto-ontology"
MANUAL_ONTOLOGY = EXAMPLE / "manual-ontology.json"
AUTO_ONTOLOGY_VERSION = "1.3.0"
AUTO_ONTOLOGY_COMMIT = "25318762ed36b717b4d87a6826e09ea42fccef3f"
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class Concept(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    label: str = Field(min_length=1)
    table: str = Field(min_length=1)
    fields: dict[str, str]


class OntologyRelationship(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str
    from_concept: str
    from_field: str
    to_concept: str
    to_field: str
    meaning: str


class ManualOntology(BaseModel):
    """Closed, reviewable business mapping; never presented as model output."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    ontology_id: str
    version: str
    origin: str
    description: str
    concepts: dict[str, Concept]
    relationships: tuple[OntologyRelationship, ...]
    review_goal: str


class OntologyBindingError(ValueError):
    """Raised when a manual ontology or approved Reaction no longer matches."""


def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(encoded.encode("utf-8")).hexdigest()


def ontology_digest(ontology: ManualOntology) -> str:
    return _canonical_hash(ontology.model_dump(mode="json"))


def assert_ontology_binding(manifest: dict[str, Any], current: ManualOntology) -> None:
    """Require a new replay and approval whenever the mapped ontology changes."""
    observed = ontology_digest(current)
    expected = manifest.get("ontology_sha256")
    reaction = manifest.get("reaction", {})
    if observed != expected or observed not in str(reaction.get("version", "")):
        raise OntologyBindingError(
            "approved Reaction is stale: the ontology digest changed; stage, replay, and approve a new version"
        )


def _official_extractor():
    """Load the exact pinned upstream package and reject lookalike installations."""
    try:
        extract_module = importlib.import_module("auto_ontology.catalog.extract")
        sqlite_module = importlib.import_module("auto_ontology.connectors.sqlite")
        ontology_package = importlib.import_module("auto_ontology")
    except ImportError as error:
        raise RuntimeError(
            "NVIDIA Auto Ontology is optional. Install its v1.3.0 checkout as described in "
            "examples/reflex-builder/auto-ontology/README.md, then rerun this demo with that Python."
        ) from error
    try:
        version = package_metadata.version("auto-ontology-server")
    except package_metadata.PackageNotFoundError as error:
        raise RuntimeError("the imported Auto Ontology checkout has no installed distribution metadata") from error
    package_root = Path(ontology_package.__file__).resolve().parent.parent
    try:
        commit = subprocess.run(
            ["git", "-C", str(package_root), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True, timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError("cannot verify the Auto Ontology source checkout commit") from error
    if version != AUTO_ONTOLOGY_VERSION or commit != AUTO_ONTOLOGY_COMMIT:
        raise RuntimeError(
            f"expected auto-ontology-server {AUTO_ONTOLOGY_VERSION} at {AUTO_ONTOLOGY_COMMIT}; "
            f"found version {version} at {commit}"
        )
    return version, commit, extract_module.extract_tabular_db_data, sqlite_module.SQLiteDatabase


def make_synthetic_source(path: str | Path) -> Path:
    """Create a deterministic, local-only two-table payment sample."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(target) as database:
        database.execute("PRAGMA foreign_keys=ON")
        database.executescript("""
            CREATE TABLE IF NOT EXISTS accounts (
                account_id TEXT PRIMARY KEY,
                risk_tier TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS payments (
                payment_id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL REFERENCES accounts(account_id),
                amount REAL NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            DELETE FROM payments;
            DELETE FROM accounts;
        """)
        account_rows = [(f"acct-{index:02d}", "high" if index in {1, 4, 7} else "standard")
                        for index in range(1, 9)]
        database.executemany("INSERT INTO accounts VALUES (?,?)", account_rows)
        first_day = datetime(2026, 1, 1, tzinfo=timezone.utc)
        training = [(f"pay-{i:03d}", f"acct-{i % 8 + 1:02d}", float(45 + (i * 37) % 240),
                     "exception" if i % 4 == 0 else "settled",
                     (first_day + timedelta(days=i)).isoformat()) for i in range(24)]
        holdout_values = (720, 65, 1480, 350, 120, 900, 70, 635)
        holdout_statuses = ("exception", "settled", "exception", "exception",
                            "exception", "settled", "exception", "exception")
        holdout = [(f"pay-{24+i:03d}", f"acct-{(i * 3) % 8 + 1:02d}", float(amount), status,
                    (first_day + timedelta(days=24+i)).isoformat())
                   for i, (amount, status) in enumerate(zip(holdout_values, holdout_statuses))]
        database.executemany("INSERT INTO payments VALUES (?,?,?,?,?)", [*training, *holdout])
    return target


def _read_ontology(path: Path = MANUAL_ONTOLOGY) -> ManualOntology:
    ontology = ManualOntology.model_validate_json(path.read_text())
    if "manually supplied" not in ontology.origin.casefold():
        raise ValueError("the sample ontology must remain explicitly labeled as manually supplied")
    return ontology


def _safe_identifier(value: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise OntologyBindingError(f"unsafe SQL identifier in ontology mapping: {value!r}")
    return '"' + value + '"'


def _validate_ontology_against_catalog(ontology: ManualOntology, catalog: dict[str, Any]) -> None:
    tables = catalog["tables"]
    columns = catalog["columns"]
    foreign_keys = catalog["fks"]
    tables_seen = {(str(row["table_schema"]), str(row["table_name"])) for row in tables.to_dict("records")}
    columns_seen = {(str(row["table_name"]), str(row["column_name"])) for row in columns.to_dict("records")}
    missing = []
    for concept_id, concept in ontology.concepts.items():
        if ("main", concept.table) not in tables_seen:
            missing.append(f"concept {concept_id}: table {concept.table!r} is missing")
        for semantic_name, column in concept.fields.items():
            if (concept.table, column) not in columns_seen:
                missing.append(f"concept {concept_id}.{semantic_name}: column {concept.table}.{column} is missing")
    for relation in ontology.relationships:
        try:
            left = ontology.concepts[relation.from_concept]
            right = ontology.concepts[relation.to_concept]
            from_column = left.fields[relation.from_field]
            to_column = right.fields[relation.to_field]
        except KeyError as error:
            missing.append(f"relationship {relation.id}: unknown concept or semantic field {error}")
            continue
        declared = {(str(row["table_name"]), str(row["column_name"]),
                     str(row["referenced_table"]), str(row["referenced_column"]))
                    for row in foreign_keys.to_dict("records")}
        if (left.table, from_column, right.table, to_column) not in declared:
            missing.append(
                f"relationship {relation.id}: {left.table}.{from_column} -> {right.table}.{to_column} "
                "is not declared by the source foreign key"
            )
    if missing:
        raise OntologyBindingError("manual ontology does not match Auto Ontology's catalog: " + "; ".join(missing))


def _schema_digest(catalog: dict[str, Any]) -> str:
    record: dict[str, Any] = {"database_name": catalog["database_name"]}
    for key in ("tables", "columns", "pks", "fks"):
        frame = catalog[key].sort_values(list(catalog[key].columns), kind="stable")
        record[key] = json.loads(frame.to_json(orient="records", date_format="iso"))
    return _canonical_hash(record)


def _mapped_query(ontology: ManualOntology) -> str:
    payment = ontology.concepts["payment"]
    account = ontology.concepts["account"]
    relationship = ontology.relationships[0]
    join_left = payment.fields[relationship.from_field]
    join_right = account.fields[relationship.to_field]
    select_fields = (
        ("payment_id", payment.table, payment.fields["id"]),
        ("payment_amount", payment.table, payment.fields["amount"]),
        ("exception_status", payment.table, payment.fields["status"]),
        ("payment_account_id", payment.table, join_left),
        ("created_at", payment.table, payment.fields["event_time"]),
        ("account_risk_tier", account.table, account.fields["risk_tier"]),
    )
    select_sql = ", ".join(
        f"{alias}." + _safe_identifier(column) + f" AS {_safe_identifier(output)}"
        for output, table, column in select_fields
        for alias in (["p"] if table == payment.table else ["a"])
    )
    return (f"SELECT {select_sql} FROM {_safe_identifier(payment.table)} AS p "
            f"JOIN {_safe_identifier(account.table)} AS a ON "
            f"p.{_safe_identifier(join_left)} = a.{_safe_identifier(join_right)} "
            f"ORDER BY p.{_safe_identifier(payment.fields['event_time'])}, "
            f"p.{_safe_identifier(payment.fields['id'])}")


def _events_from_query(frame, source_sha256: str, schema_sha256: str,
                       ontology_sha256: str) -> list[NativeEvent]:
    rows = frame.to_dict(orient="records")
    events = []
    for row in rows:
        at = datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00"))
        account_id = str(row["payment_account_id"])
        events.append(NativeEvent(
            event_id=stable_id("auto-ontology-synthetic-payment", source_sha256, str(row["payment_id"])),
            event_type="payment.review", event_time=at, entity_ids=(account_id,),
            attributes={"payment_id": str(row["payment_id"]), "payment_amount": float(row["payment_amount"]),
                        "exception_status": str(row["exception_status"]),
                        "account_risk_tier": str(row["account_risk_tier"]),
                        "payment_account_id": account_id},
            source="synthetic SQLite via NVIDIA Auto Ontology SQLite connector",
            provenance={"source_sha256": source_sha256, "schema_sha256": schema_sha256,
                        "ontology_sha256": ontology_sha256,
                        "metadata_extractor": "auto_ontology.catalog.extract.extract_tabular_db_data",
                        "manual_ontology": True},
        ))
    return events


def _fit_policy(training: list[NativeEvent]) -> dict[str, float]:
    amounts = [float(event.attributes["payment_amount"]) for event in training]
    center = statistics.median(amounts)
    mad = statistics.median([abs(amount - center) for amount in amounts])
    threshold = center + 3.0 * 1.4826 * mad
    return {"median_amount": round(center, 4), "mad_amount": round(mad, 4),
            "review_threshold": round(threshold, 4),
            "fit_rows": len(amounts), "threshold_rule": "median + 3 × 1.4826 × MAD; fitted on chronological training rows"}


def _reaction(ontology_sha256: str, policy: dict[str, Any]) -> tuple[ReactionDefinition, FunctionRegistry]:
    function_ref = FunctionRef(function_id="reflex.auto-ontology.payment-review", version="1", kind="lens")
    reaction_version = f"v1+ontology.sha256.{ontology_sha256}+policy.sha256.{_canonical_hash(policy)}"
    definition = ReactionDefinition(
        reaction_id="reflex.auto-ontology.synthetic-payment-review", version=reaction_version,
        subscriptions=("payment.review",),
        nodes=(ReactionNode(node_id="map-and-review", function=function_ref,
                            accepts_event_types=("payment.review",)),),
    )

    def review(event: NativeEvent, _state: dict[str, Any]) -> list[ObservationEvent]:
        attrs = event.attributes
        amount = float(attrs["payment_amount"])
        status = str(attrs["exception_status"])
        risk_tier = str(attrs["account_risk_tier"])
        threshold = float(policy["review_threshold"])
        flagged_amount = status == "exception" and amount >= threshold
        flagged_risk = risk_tier == "high" and amount >= threshold * .8
        review_flag = flagged_amount or flagged_risk
        reasons = []
        if flagged_amount:
            reasons.append("exception payment exceeds training-derived amount threshold")
        if flagged_risk:
            reasons.append("high-risk account exceeds 80% of training-derived threshold")
        return [ObservationEvent(
            event_id=stable_id("reflex-auto-ontology-finding", reaction_version, event.event_id),
            event_type="observation.payment_review", event_time=event.event_time,
            entity_ids=event.entity_ids, source="reflex.auto_ontology_bridge",
            parent_event_ids=(event.event_id,), causation_id=event.event_id,
            lens_id=function_ref.function_id, lens_version=function_ref.version,
            subject=event.event_id,
            payload={"review": review_flag, "action": "review" if review_flag else "record",
                     "payment_id": str(attrs["payment_id"]),
                     "amount": amount, "threshold": threshold, "risk_tier": risk_tier,
                     "reasons": reasons, "evaluator_labels_used": False,
                     "external_action_enabled": False},
        )]

    registry = FunctionRegistry()
    registry.register(function_ref, review, description="Deterministic ontology-mapped payment review lens",
                      provider="reflex.auto_ontology_bridge", provider_version="1")
    registry.bind(definition)
    return definition, registry


def _load_catalog(source: Path, extractor, sqlite_connector):
    connector = sqlite_connector("sqlite:///" + str(source.resolve()))
    try:
        return extractor(connector)
    finally:
        connector.close()


def _extract(output: Path, ontology: ManualOntology, extractor, sqlite_connector):
    source = output / "synthetic-payments.sqlite"
    if not source.is_file():
        make_synthetic_source(source)
    catalog = _load_catalog(source, extractor, sqlite_connector)
    _validate_ontology_against_catalog(ontology, catalog)
    schema_hash = _schema_digest(catalog)
    source_hash = sha256(source.read_bytes()).hexdigest()
    query = _mapped_query(ontology)
    connector = sqlite_connector("sqlite:///" + str(source.resolve()))
    try:
        joined = connector.execute(query)
    finally:
        connector.close()
    return source, catalog, joined, source_hash, schema_hash


def _new_runtime(output: Path, registry: FunctionRegistry):
    store = EventStore(output / "evidence.duckdb")
    state = StateStore(output / "runtime-state.sqlite")
    return ReactionRuntime(store, state, registry), store, state


def prepare(workspace: str | Path) -> dict[str, Any]:
    """Run NVIDIA metadata extraction and stage a manually authored ontology."""
    version, commit, extractor, sqlite_connector = _official_extractor()
    output = Path(workspace).resolve()
    output.mkdir(parents=True, exist_ok=True)
    candidate_path = output / "candidate.json"
    if candidate_path.is_file():
        prior = json.loads(candidate_path.read_text())
        if prior.get("status") == "approved":
            raise ValueError("this workspace already contains an approved candidate; use a fresh directory to restage")
    ontology = _read_ontology()
    ontology_copy = output / "manual-ontology.json"
    ontology_copy.write_text(ontology.model_dump_json(indent=2) + "\n")
    source, catalog, joined, source_hash, schema_hash = _extract(output, ontology, extractor, sqlite_connector)
    ontology_hash = ontology_digest(ontology)
    events = _events_from_query(joined, source_hash, schema_hash, ontology_hash)
    if len(events) != 32:
        raise RuntimeError(f"expected 32 synthetic source events, received {len(events)}")
    training, holdout = events[:24], events[24:]
    policy = _fit_policy(training)
    reaction, registry = _reaction(ontology_hash, policy)
    bound = registry.bind(reaction)
    function = bound[reaction.nodes[0].function.ref].function
    preview_findings = [finding for event in training for finding in function(event, {})]
    preview_flags = [finding for finding in preview_findings if finding.payload["review"]]
    change = ontology.model_copy(update={"version": ontology.version + ".changed"})
    stale_rejected = False
    stale_detail = ""
    try:
        assert_ontology_binding({"ontology_sha256": ontology_hash, "reaction": reaction.model_dump(mode="json")}, change)
    except OntologyBindingError as error:
        stale_rejected = True
        stale_detail = str(error)
    candidate = {
        "candidate_id": "auto-ontology-synthetic-payment-v1",
        "status": "staged",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "auto_ontology": {"distribution": "auto-ontology-server", "version": version,
                          "commit": commit, "metadata_extractor": "auto_ontology.catalog.extract.extract_tabular_db_data",
                          "catalog_tables": len(catalog["tables"]), "catalog_columns": len(catalog["columns"]),
                          "source_foreign_keys": len(catalog["fks"]),
                          "semantic_compilation": "not run; this demonstration uses a manually supplied ontology"},
        "ontology_origin": ontology.origin,
        "ontology_sha256": ontology_hash,
        "source_sha256": source_hash,
        "schema_sha256": schema_hash,
        "source_path": str(source),
        "ontology_path": str(ontology_copy),
        "mapped_query": _mapped_query(ontology),
        "mapped_fields": {concept_id: {semantic: column for semantic, column in concept.fields.items()}
                          for concept_id, concept in ontology.concepts.items()},
        "mapped_relationships": [relationship.model_dump(mode="json") for relationship in ontology.relationships],
        "split": {"training": len(training), "holdout": len(holdout), "order": "created_at ascending"},
        "policy": policy,
        "reaction": reaction.model_dump(mode="json"),
        "preview": {"training_events": len(training), "findings": len(preview_findings),
                    "review_flags": len(preview_flags),
                    "examples": [{"payment_id": finding.payload.get("payment_id", ""),
                                  "event_id": finding.parent_event_ids[0],
                                  "review": finding.payload["review"],
                                  "amount": finding.payload["amount"],
                                  "threshold": finding.payload["threshold"]}
                                 for finding in preview_findings[:6]],
                    "labels_used": False},
        "stale_ontology_change_check": {"changed_ontology_rejected": stale_rejected,
                                        "reason": stale_detail},
        "safety": {"review_only": True, "llm_calls": 0, "external_actions": False},
    }
    _write_json(candidate_path, candidate)
    runtime, store, state = _new_runtime(output, registry)
    try:
        for event in training:
            run = runtime.process(event, reaction)
            if run.status != "succeeded":
                raise RuntimeError(f"training replay failed for {event.event_id}: {run.errors}")
    finally:
        store.close()
        state.close()
    _write_json(output / "prepare-report.json", candidate)
    return {"command": "prepare", "workspace": str(output), "status": candidate["status"],
            "auto_ontology": candidate["auto_ontology"], "source_rows": len(events),
            "training_rows": len(training), "holdout_rows": len(holdout),
            "training_review_flags": len(preview_flags), "ontology_sha256": ontology_hash,
            "reaction_version": reaction.version,
            "manual_ontology": ontology.origin,
            "stale_ontology_change_rejected": stale_rejected,
            "next": "inspect prepare-report.json, then run approve and score as separate commands"}


def _load_workspace(workspace: str | Path):
    version, commit, extractor, sqlite_connector = _official_extractor()
    output = Path(workspace).resolve()
    candidate_path = output / "candidate.json"
    if not candidate_path.is_file():
        raise FileNotFoundError(f"no staged candidate found at {candidate_path}; run prepare first")
    candidate = json.loads(candidate_path.read_text())
    ontology = _read_ontology(output / "manual-ontology.json")
    source, catalog, joined, source_hash, schema_hash = _extract(output, ontology, extractor, sqlite_connector)
    if candidate["source_sha256"] != source_hash or candidate["schema_sha256"] != schema_hash:
        raise OntologyBindingError("source schema or sample changed; prepare and replay a new candidate")
    assert_ontology_binding(candidate, ontology)
    if candidate["auto_ontology"]["version"] != version or candidate["auto_ontology"]["commit"] != commit:
        raise OntologyBindingError("Auto Ontology version differs from the candidate's pinned metadata provenance")
    events = _events_from_query(joined, source_hash, schema_hash, ontology_digest(ontology))
    reaction = ReactionDefinition.model_validate(candidate["reaction"])
    return output, candidate, ontology, events, reaction


def approve(workspace: str | Path) -> dict[str, Any]:
    """Promote a staged candidate only after its replay and digests are reviewed."""
    output, candidate, _ontology, _events, _reaction_def = _load_workspace(workspace)
    if candidate.get("status") != "staged":
        raise ValueError(f"candidate must be staged; found {candidate.get('status')!r}")
    candidate["status"] = "approved"
    candidate["approved_at"] = datetime.now(timezone.utc).isoformat()
    candidate["approval_record"] = "explicit local CLI approve command"
    _write_json(output / "candidate.json", candidate)
    return {"command": "approve", "candidate_id": candidate["candidate_id"],
            "status": candidate["status"], "reaction_version": candidate["reaction"]["version"],
            "approved_at": candidate["approved_at"], "external_actions": False}


def score(workspace: str | Path) -> dict[str, Any]:
    """Score chronological holdout events through REFLEX's approved runtime."""
    output, candidate, _ontology, events, reaction = _load_workspace(workspace)
    if candidate.get("status") != "approved":
        raise PermissionError("scoring requires a separately approved candidate")
    if not candidate.get("approval_record"):
        raise PermissionError("approval provenance is missing")
    registry = FunctionRegistry()
    _definition, registered = _reaction(candidate["ontology_sha256"], candidate["policy"])
    registry.register_many([registered.resolve(reaction.nodes[0].function)])
    runtime, store, state = _new_runtime(output, registry)
    holdout = events[int(candidate["split"]["training"]):]
    runs = []
    result_rows = []
    try:
        for event in holdout:
            run = runtime.process(event, reaction)
            runs.append(run)
            emitted = [item for item in store.all_events()
                       if item.event_kind == "observation" and item.parent_event_ids == (event.event_id,)]
            finding = emitted[-1] if emitted else None
            if run.status != "succeeded" or not finding:
                raise RuntimeError(f"approved Reaction did not produce evidence for {event.event_id}: {run.errors}")
            result_rows.append({"payment_id": event.attributes["payment_id"], "event_id": event.event_id,
                                "amount": event.attributes["payment_amount"],
                                "exception_status": event.attributes["exception_status"],
                                "account_risk_tier": event.attributes["account_risk_tier"],
                                "review": finding.payload["review"], "reasons": finding.payload["reasons"],
                                "observation_id": finding.event_id, "reaction_run_id": run.run_id})
    finally:
        store.close()
        state.close()
    result = {"command": "score", "candidate_id": candidate["candidate_id"],
              "reaction_version": reaction.version, "ontology_sha256": candidate["ontology_sha256"],
              "holdout_events_scored": len(holdout), "review_flags": sum(bool(row["review"]) for row in result_rows),
              "results": result_rows, "evidence_ledger": str(output / "evidence.duckdb"),
              "reaction_runs": len(runs), "llm_calls": 0, "external_actions": False,
              "limitation": "Synthetic holdout output demonstrates mapping and replay, not production performance or anomaly accuracy."}
    _write_json(output / "score-report.json", result)
    return result


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, default=str, sort_keys=True) + "\n")


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="reflex auto-ontology-demo",
                                     description="Optional pinned NVIDIA metadata bridge with a manual synthetic ontology")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("prepare", "approve", "score"):
        command_parser = sub.add_parser(command)
        command_parser.add_argument("--workspace", type=Path, required=True,
                                    help="local folder for the synthetic source, candidate, and evidence")
    args = parser.parse_args(argv)
    try:
        result = {"prepare": prepare, "approve": approve, "score": score}[args.command](args.workspace)
    except (FileNotFoundError, PermissionError, RuntimeError, ValueError) as error:
        parser.exit(2, f"auto-ontology-demo: {error}\n")
    print(json.dumps(result, indent=2, default=str))
    return 0
