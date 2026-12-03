"""Source-agnostic schema and relationship evidence for ontology discovery.

Adapters only describe local data. They do not attach business meaning to a
field or turn a measured overlap into a trusted relationship. Every join in
this module is explicitly a hypothesis that a later author and reviewer must
inspect.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field


class FrozenRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ColumnProfile(FrozenRecord):
    name: str
    inferred_type: str
    observed: int
    null_count: int
    distinct_count: int
    uniqueness_ratio: float
    primary_key_candidate: bool
    timestamp_parse_count: int
    timestamp_format_evidence: tuple[str, ...]
    unit_hint: str | None
    unit_evidence: str | None


class TableProfile(FrozenRecord):
    name: str
    source_path: str
    source_format: str
    source_sha256: str
    source_rows_seen: int
    sampled_rows: int
    sample_limit: int
    fields: tuple[ColumnProfile, ...]
    primary_key_candidates: tuple[str, ...]


class RelationshipHypothesis(FrozenRecord):
    hypothesis_id: str
    from_table: str
    from_field: str
    to_table: str
    to_field: str
    proposed_cardinality: str
    source_non_null: int
    source_distinct: int
    matched_source_values: int
    source_match_rate: float
    target_match_rate: float
    target_non_null: int
    target_distinct: int
    target_unique_rate: float
    name_similarity: bool
    type_compatibility: str = "unrecorded_legacy"
    status: str = "hypothesis_only"
    evidence: str


class SourceCatalog(FrozenRecord):
    schema_version: str = "reflex.source-catalog.v2"
    source_fingerprint: str
    tables: tuple[TableProfile, ...]
    relationship_hypotheses: tuple[RelationshipHypothesis, ...]
    profile_policy: str


@dataclass(frozen=True)
class SourceBundle:
    """A public metadata catalog plus local sampled rows for validated replay."""

    catalog: SourceCatalog
    rows_by_table: dict[str, tuple[dict[str, Any], ...]]


class SourceAdapter(Protocol):
    """Common deterministic interface implemented by source-format readers."""

    def load(self, path: Path, sample_limit: int) -> tuple[str, list[dict[str, Any]], int | None, tuple[str, ...]]: ...


_NULLS = {"", "null", "none", "na", "n/a"}
_UNIT_RULES = (
    (re.compile(r"(?:^|[_ ])usd(?:$|[_ ])", re.I), "USD", "column name explicitly says USD"),
    (re.compile(r"(?:^|[_ ])eur(?:$|[_ ])", re.I), "EUR", "column name explicitly says EUR"),
    (re.compile(r"(?:^|[_ ])gbp(?:$|[_ ])", re.I), "GBP", "column name explicitly says GBP"),
    (re.compile(r"(?:^|[_ ])cents?(?:$|[_ ])", re.I), "minor currency units", "column name explicitly says cents"),
    (re.compile(r"(?:^|[_ ])(?:ms|millisecond)s?(?:$|[_ ])", re.I), "milliseconds", "column name explicitly says milliseconds"),
    (re.compile(r"(?:^|[_ ])seconds?(?:$|[_ ])", re.I), "seconds", "column name explicitly says seconds"),
    (re.compile(r"(?:^|[_ ])minutes?(?:$|[_ ])", re.I), "minutes", "column name explicitly says minutes"),
    (re.compile(r"(?:^|[_ ])hours?(?:$|[_ ])", re.I), "hours", "column name explicitly says hours"),
    (re.compile(r"(?:^|[_ ])(?:pct|percent|percentage)(?:$|[_ ])", re.I), "percent", "column name explicitly says percent"),
)


def _is_null(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip().casefold() in _NULLS)


def _value_key(value: Any) -> str:
    """Normalize only representational differences for overlap measurement."""
    if isinstance(value, bool):
        return str(value).casefold()
    if isinstance(value, (int, float)):
        return str(value)
    return str(value).strip().casefold()


def _normalize_name(value: str) -> str:
    # Split camel/Pascal case before folding. Real database schemas commonly
    # use CustomerID while CSV/export conventions use customer_id; without
    # this step equal names were missed and no relationship hypothesis formed.
    split_case = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", value)
    name = re.sub(r"[^a-z0-9]+", "_", split_case.casefold()).strip("_")
    return re.sub(r"(?:_id|_key|_code|_ref|_reference)$", "", name)


def _has_key_suffix(value: str) -> bool:
    split_case = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", value)
    name = re.sub(r"[^a-z0-9]+", "_", split_case.casefold()).strip("_")
    return bool(re.search(r"(?:^|_)(?:id|key|code|ref|reference)$", name))


def _type_compatibility(left: ColumnProfile, right: ColumnProfile) -> str | None:
    """Classify representations that can be compared without calling them equivalent.

    Numeric-to-string comparisons are intentionally allowed only when at least
    one side is explicitly key-like, since exported numeric keys often change
    representation. They remain overlap hypotheses, never semantic facts.
    """
    if left.inferred_type == right.inferred_type and left.inferred_type != "unknown":
        return "same_inferred_type"
    numeric = {"integer", "number"}
    if left.inferred_type in numeric and right.inferred_type in numeric:
        return "numeric_representation"
    if {left.inferred_type, right.inferred_type} <= {"string", "categorical", "integer", "number"}:
        if left.primary_key_candidate or right.primary_key_candidate or _has_key_suffix(left.name) or _has_key_suffix(right.name):
            return "identifier_representation"
    return None


def _infer_type(values: list[Any]) -> tuple[str, int, tuple[str, ...]]:
    present = [value for value in values if not _is_null(value)]
    if not present:
        return "unknown", 0, ()
    if all(isinstance(value, bool) or str(value).casefold() in {"true", "false"} for value in present):
        return "boolean", 0, ()
    parsed_numbers: list[float] = []
    numeric = True
    integer = True
    for value in present:
        if isinstance(value, bool):
            numeric = False
            break
        try:
            number = float(value)
            parsed_numbers.append(number)
            integer = integer and number.is_integer()
        except (TypeError, ValueError, OverflowError):
            numeric = False
            break
    if numeric:
        return ("integer" if integer else "number"), 0, ()
    parsed_times: list[datetime] = []
    formats: set[str] = set()
    for value in present:
        if not isinstance(value, str):
            continue
        try:
            parsed_times.append(datetime.fromisoformat(value.replace("Z", "+00:00")))
            formats.add("ISO-8601")
        except ValueError:
            continue
    if len(parsed_times) / len(present) >= .8:
        return "datetime", len(parsed_times), tuple(sorted(formats))
    if len({str(value) for value in present}) <= 40:
        return "categorical", 0, ()
    return "string", 0, ()


def _column_profile(name: str, values: list[Any]) -> ColumnProfile:
    observed_values = [value for value in values if not _is_null(value)]
    distinct = {_value_key(value) for value in observed_values}
    ratio = (len(distinct) / len(observed_values)) if observed_values else 0.0
    inferred_type, time_count, time_formats = _infer_type(values)
    # Numeric-looking identifiers and taxonomy codes are labels, not quantities.
    # Keep their observed values intact while avoiding misleading numeric types
    # such as treating CAMEO code "01" as an arithmetic measurement.
    normalized_name = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")
    code_field = bool(re.search(r"(?:^|_)(?:code|class|type|religion|ethnic)(?:_|$)", normalized_name)
                      or normalized_name.endswith("code") or normalized_name.endswith("class")
                      or normalized_name.endswith("_collection_id"))
    if code_field and observed_values:
        inferred_type, time_count, time_formats = "categorical", 0, ()
    elif (normalized_name.endswith("_id") or normalized_name.endswith("id")
          or normalized_name.endswith("_key")) and observed_values:
        inferred_type, time_count, time_formats = "string", 0, ()
    unit_hint = unit_evidence = None
    for pattern, hint, evidence in _UNIT_RULES:
        if pattern.search(name):
            unit_hint, unit_evidence = hint, evidence
            break
    return ColumnProfile(name=name, inferred_type=inferred_type, observed=len(values),
        null_count=len(values) - len(observed_values), distinct_count=len(distinct),
        uniqueness_ratio=round(ratio, 6),
        primary_key_candidate=bool(observed_values) and len(distinct) == len(observed_values)
            and len(observed_values) == len(values),
        timestamp_parse_count=time_count, timestamp_format_evidence=time_formats,
        unit_hint=unit_hint, unit_evidence=unit_evidence)


class DelimitedTextAdapter:
    """CSV and TSV reader with deterministic bounded samples."""

    def load(self, path: Path, sample_limit: int):
        delimiter = "\t" if path.suffix.casefold() == ".tsv" else ","
        rows: list[dict[str, Any]] = []
        seen = 0
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, delimiter=delimiter)
            if not reader.fieldnames:
                raise ValueError(f"delimited source {path} has no header row")
            headers = [name.strip() for name in reader.fieldnames if name and name.strip()]
            if len(set(headers)) != len(headers):
                raise ValueError(f"delimited source {path} has duplicate or blank column names")
            for row in reader:
                seen += 1
                if len(rows) < sample_limit:
                    rows.append({key.strip(): value for key, value in row.items() if key and key.strip()})
        return ("tsv" if delimiter == "\t" else "csv"), rows, seen, tuple(headers)


class JsonRecordsAdapter:
    """JSON array/object-of-records and JSON Lines reader."""

    def load(self, path: Path, sample_limit: int):
        if path.suffix.casefold() == ".jsonl":
            records = []
            seen = 0
            fields: set[str] = set()
            with path.open(encoding="utf-8") as stream:
                for line_number, line in enumerate(stream, 1):
                    if not line.strip():
                        continue
                    item = json.loads(line)
                    if not isinstance(item, dict):
                        raise ValueError(f"JSONL row {line_number} must be an object")
                    seen += 1
                    fields.update(item)
                    if len(records) < sample_limit:
                        records.append(item)
            return "jsonl", records, seen, tuple(sorted(fields))
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict) and isinstance(payload.get("records"), list):
            payload = payload["records"]
        if isinstance(payload, dict):
            payload = [payload]
        if not isinstance(payload, list) or any(not isinstance(item, dict) for item in payload):
            raise ValueError("JSON source must contain an object, an array of objects, or {records: [...]}")
        records = payload[:sample_limit]
        fields = sorted({key for row in payload for key in row})
        return "json", records, len(payload), tuple(fields)


class SQLiteAdapter:
    """Built-in SQLite reader; no NVIDIA service or optional dependency required."""

    def load_database(self, path: Path, sample_limit: int) -> tuple[list[tuple[str, str, list[dict[str, Any]], int | None, tuple[str, ...], tuple[str, ...]]], tuple[tuple[str, str, str, str], ...]]:
        result = []
        foreign_keys = []
        with sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True) as database:
            tables = [row[0] for row in database.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            for table in tables:
                quoted = '"' + table.replace('"', '""') + '"'
                info = database.execute(f"PRAGMA table_info({quoted})").fetchall()
                fields = tuple(str(row[1]) for row in info)
                primary = tuple(str(row[1]) for row in sorted(info, key=lambda row: int(row[5]) if row[5] else 9999) if row[5])
                sample = database.execute(f"SELECT * FROM {quoted} LIMIT ?", (sample_limit,)).fetchall()
                rows = [dict(zip(fields, row, strict=True)) for row in sample]
                count = int(database.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0])
                result.append((table, "sqlite", rows, count, fields, primary))
                for fk in database.execute(f"PRAGMA foreign_key_list({quoted})").fetchall():
                    foreign_keys.append((table, str(fk[3]), str(fk[2]), str(fk[4])))
        return result, tuple(foreign_keys)


def _profile_table(name: str, path: Path, source_format: str, digest: str,
                   rows: list[dict[str, Any]], source_rows_seen: int, sample_limit: int, declared_fields: tuple[str, ...],
                   declared_primary: tuple[str, ...] = ()) -> tuple[TableProfile, dict[str, list[Any]]]:
    fields = sorted(set(declared_fields) | {key for row in rows for key in row})
    values = {field: [row.get(field) for row in rows] for field in fields}
    profiles = tuple(_column_profile(field, values[field]) for field in fields)
    candidates = tuple(sorted(set(declared_primary) | {profile.name for profile in profiles if profile.primary_key_candidate}))
    return TableProfile(name=name, source_path=str(path), source_format=source_format,
        source_sha256=digest, source_rows_seen=source_rows_seen, sampled_rows=len(rows), sample_limit=sample_limit,
        fields=profiles, primary_key_candidates=candidates), values


def _hypotheses(tables: list[TableProfile], values_by_table: dict[str, dict[str, list[Any]]],
                declared_fks: tuple[tuple[str, str, str, str], ...] = ()) -> tuple[RelationshipHypothesis, ...]:
    profiles = {(table.name, field.name): field for table in tables for field in table.fields}
    candidates: list[RelationshipHypothesis] = []
    declared = set(declared_fks)
    for source in tables:
        for target in tables:
            if source.name == target.name:
                continue
            for left in source.fields:
                left_vals = [value for value in values_by_table[source.name][left.name] if not _is_null(value)]
                if not left_vals:
                    continue
                left_set = {_value_key(value) for value in left_vals}
                for right in target.fields:
                    right_vals = [value for value in values_by_table[target.name][right.name] if not _is_null(value)]
                    if not right_vals:
                        continue
                    right_set = {_value_key(value) for value in right_vals}
                    matched = len(left_set & right_set)
                    coverage = matched / len(left_set)
                    target_coverage = matched / len(right_set)
                    target_unique = len(right_set) / len(right_vals)
                    source_unique = profiles[(source.name, left.name)].uniqueness_ratio
                    name_match = _normalize_name(left.name) == _normalize_name(right.name)
                    keyish = (_has_key_suffix(left.name) or _has_key_suffix(right.name)
                              or profiles[(source.name, left.name)].primary_key_candidate
                              or profiles[(target.name, right.name)].primary_key_candidate)
                    is_declared = (source.name, left.name, target.name, right.name) in declared
                    type_compatibility = _type_compatibility(left, right)
                    if not is_declared and (not keyish or not type_compatibility):
                        continue
                    if target_unique >= .95 and coverage >= .8:
                        cardinality = "one-to-one" if source_unique >= .95 else "many-to-one"
                    elif source_unique >= .95 and target_coverage >= .8:
                        cardinality = "one-to-many"
                    else:
                        continue
                    hypothesis_id = f"rel:{source.name}.{left.name}->{target.name}.{right.name}"
                    evidence = (f"sample overlap {matched}/{len(left_set)} distinct source values; "
                                f"target value coverage {target_coverage:.3f}; "
                                f"target uniqueness {len(right_set)}/{len(right_vals)}; "
                                f"field-name bases {'match' if name_match else 'do not match'}; "
                                f"type compatibility={type_compatibility or 'declared-schema-only'}; "
                                f"declared database foreign key={is_declared}")
                    candidates.append(RelationshipHypothesis(hypothesis_id=hypothesis_id,
                        from_table=source.name, from_field=left.name, to_table=target.name, to_field=right.name,
                        proposed_cardinality=cardinality, source_non_null=len(left_vals), source_distinct=len(left_set),
                        matched_source_values=matched, source_match_rate=round(coverage, 6),
                        target_match_rate=round(target_coverage, 6),
                        target_non_null=len(right_vals), target_distinct=len(right_set),
                        target_unique_rate=round(target_unique, 6), name_similarity=name_match,
                        type_compatibility=type_compatibility or "declared_schema",
                        evidence=evidence))
    return tuple(sorted(candidates, key=lambda item: item.hypothesis_id))


def profile_sources(paths: list[str | Path], *, sample_limit: int = 5000) -> SourceBundle:
    """Profile CSV, TSV, JSON/JSONL, and SQLite sources with one evidence contract."""
    if not paths:
        raise ValueError("provide at least one local source file")
    if isinstance(sample_limit, bool) or sample_limit < 1 or sample_limit > 100_000:
        raise ValueError("sample_limit must be between 1 and 100000")
    resolved = [Path(path).expanduser().resolve() for path in paths]
    if any(not path.is_file() for path in resolved):
        missing = next(path for path in resolved if not path.is_file())
        raise FileNotFoundError(missing)
    if len({path.name.casefold() for path in resolved}) != len(resolved):
        raise ValueError("source filenames must be unique so table identities remain unambiguous")
    source_descriptors = []
    tables: list[TableProfile] = []
    raw: dict[str, tuple[dict[str, Any], ...]] = {}
    values_by_table: dict[str, dict[str, list[Any]]] = {}
    declared_fks: list[tuple[str, str, str, str]] = []
    for path in resolved:
        file_digest = hashlib.sha256(path.read_bytes()).hexdigest()
        source_descriptors.append({"name": path.name, "sha256": file_digest})
        suffix = path.suffix.casefold()
        if suffix in {".sqlite", ".db"}:
            db_tables, fks = SQLiteAdapter().load_database(path, sample_limit)
            declared_fks.extend(fks)
            for table_name, fmt, rows, total, fields, primary in db_tables:
                table, values = _profile_table(table_name, path, fmt, file_digest, rows,
                                               total or len(rows), sample_limit, fields, primary)
                if table_name in raw:
                    raise ValueError(f"duplicate table identity {table_name!r}; prefix source names to disambiguate")
                tables.append(table)
                raw[table_name] = tuple(rows)
                values_by_table[table_name] = values
        else:
            adapter: SourceAdapter = DelimitedTextAdapter() if suffix in {".csv", ".tsv"} else JsonRecordsAdapter()
            if suffix not in {".csv", ".tsv", ".json", ".jsonl"}:
                raise ValueError(f"unsupported source format {suffix!r}; use CSV, TSV, JSON, JSONL, SQLite, or DB")
            fmt, rows, total, fields = adapter.load(path, sample_limit)
            table_name = path.stem
            table, values = _profile_table(table_name, path, fmt, file_digest, rows,
                                           total or len(rows), sample_limit, fields)
            if table_name in raw:
                raise ValueError(f"duplicate table identity {table_name!r}; prefix source names to disambiguate")
            tables.append(table)
            raw[table_name] = tuple(rows)
            values_by_table[table_name] = values
    tables.sort(key=lambda item: item.name)
    hypotheses = _hypotheses(tables, values_by_table, tuple(declared_fks))
    fingerprint_input = {"sources": sorted(source_descriptors, key=lambda item: item["name"]),
                         "sample_limit": sample_limit, "schema_version": "reflex.source-catalog.v2"}
    source_fingerprint = hashlib.sha256(json.dumps(fingerprint_input, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    catalog = SourceCatalog(source_fingerprint=source_fingerprint, tables=tuple(tables),
        relationship_hypotheses=hypotheses,
        profile_policy=(f"Deterministic first {sample_limit} rows per source; name, type-compatibility, "
                        "key, and overlap evidence only. "
                        "Relationships are unverified hypotheses, not semantic facts."))
    return SourceBundle(catalog=catalog, rows_by_table=raw)


def materialize_hypothesis(bundle: SourceBundle, hypothesis_id: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Execute one measured local join hypothesis and verify its sample cardinality.

    Returned pairs are source rows, not semantic facts. This operation is
    deterministic and never writes to the source.
    """
    hypotheses = {item.hypothesis_id: item for item in bundle.catalog.relationship_hypotheses}
    hypothesis = hypotheses.get(hypothesis_id)
    if hypothesis is None:
        raise ValueError(f"unknown relationship hypothesis {hypothesis_id!r}")
    from_rows = bundle.rows_by_table[hypothesis.from_table]
    to_rows = bundle.rows_by_table[hypothesis.to_table]
    index: dict[str, list[dict[str, Any]]] = {}
    for row in to_rows:
        value = row.get(hypothesis.to_field)
        if not _is_null(value):
            index.setdefault(_value_key(value), []).append(row)
    pairs = []
    for row in from_rows:
        value = row.get(hypothesis.from_field)
        if _is_null(value):
            continue
        matches = index.get(_value_key(value), [])
        if hypothesis.proposed_cardinality in {"many-to-one", "one-to-one"} and len(matches) > 1:
            raise ValueError(f"hypothesis {hypothesis_id!r} violates its proposed target cardinality")
        pairs.extend((row, match) for match in matches)
    return pairs


__all__ = ["ColumnProfile", "RelationshipHypothesis", "SourceBundle", "SourceCatalog",
           "TableProfile", "materialize_hypothesis", "profile_sources"]
