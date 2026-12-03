"""Luna-assisted, source-agnostic semantic ontology proposal and review.

The module consumes the deterministic catalog in :mod:`reflex.ontology_sources`.
It knows nothing about trade, payment, or other domain policy. Model output is a
typed proposal; all source references and relationship hypotheses are checked
locally before a candidate can be staged or approved.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from reflex.chat_providers import CodexCliChat
from reflex.ontology_sources import SourceCatalog


class OntologyFieldMap(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    source_field: str
    meaning: str = Field(min_length=1, max_length=400)
    evidence: str = Field(min_length=1, max_length=400)


class OntologyEntityMap(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    entity_id: str
    label: str = Field(min_length=1, max_length=100)
    source_table: str
    table_evidence: str = Field(min_length=1, max_length=400)
    fields: dict[str, OntologyFieldMap]


class OntologyDerivedMeasure(BaseModel):
    """A documented calculation over physical fields; never a source column or code."""
    model_config = ConfigDict(frozen=True, extra="forbid")
    measure_id: str
    entity_id: str
    label: str = Field(min_length=1, max_length=100)
    source_fields: tuple[str, ...] = Field(min_length=1)
    formula_description: str = Field(min_length=1, max_length=400)
    evidence: str = Field(min_length=1, max_length=400)


class OntologyRelationshipMap(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    relationship_id: str
    from_entity: str
    from_semantic_field: str
    to_entity: str
    to_semantic_field: str
    hypothesis_id: str
    meaning: str = Field(min_length=1, max_length=400)
    evidence: str = Field(min_length=1, max_length=400)


class OntologyProposal(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    ontology_id: str
    ontology_version: str
    entities: tuple[OntologyEntityMap, ...]
    derived_measures: tuple[OntologyDerivedMeasure, ...] = ()
    relationships: tuple[OntologyRelationshipMap, ...]
    open_questions: tuple[str, ...]


class OntologyProposalError(ValueError):
    """A proposal is ambiguous, unsupported, stale, or structurally invalid."""


def canonical_digest(value: Any) -> str:
    payload = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(encoded.encode("utf-8")).hexdigest()


def profile_summary(catalog: SourceCatalog, *, focus_fields: tuple[str, ...] = ()) -> dict[str, Any]:
    """Metadata safe for authoring: omit paths and raw record values/identifiers."""
    summary = catalog.model_dump(mode="json")
    if focus_fields:
        focused = set(focus_fields)
        known = {f"{table['name']}.{field['name']}" for table in summary["tables"] for field in table["fields"]}
        unknown = focused - known
        if unknown:
            raise ValueError("unknown focus field(s): " + ", ".join(sorted(unknown)))
        for table in summary["tables"]:
            table["fields"] = [field for field in table["fields"]
                               if f"{table['name']}.{field['name']}" in focused]
            table["primary_key_candidates"] = [field for field in table["primary_key_candidates"]
                if f"{table['name']}.{field}" in focused]
        summary["relationship_hypotheses"] = [item for item in summary["relationship_hypotheses"]
            if f"{item['from_table']}.{item['from_field']}" in focused
            and f"{item['to_table']}.{item['to_field']}" in focused]
    for table in summary["tables"]:
        table.pop("source_path", None)
    return summary


def _authoring_profile_summary(catalog: SourceCatalog, *, focus_fields: tuple[str, ...] = ()) -> dict[str, Any]:
    """Compact, value-free evidence for the bounded model prompt."""
    detailed = profile_summary(catalog, focus_fields=focus_fields)
    return {
        "schema_version": detailed["schema_version"],
        "tables": [{
            "name": table["name"],
            "sampled_rows": table["sampled_rows"],
            "fields": [{key: field[key] for key in (
                "name", "inferred_type", "observed", "null_count", "distinct_count",
                "uniqueness_ratio", "primary_key_candidate", "timestamp_parse_count",
                "unit_hint")}
                for field in table["fields"]],
        } for table in detailed["tables"]],
        "relationship_hypotheses": [{key: hypothesis[key] for key in (
            "hypothesis_id", "from_table", "from_field", "to_table", "to_field",
            "proposed_cardinality", "source_match_rate", "target_match_rate",
            "target_unique_rate", "name_similarity", "type_compatibility", "status")}
            for hypothesis in detailed["relationship_hypotheses"]],
    }


def _json_object(text: str) -> dict[str, Any]:
    """Extract the first balanced object, tolerating fences without weakening types."""
    last_error: Exception | None = None
    for start, character in enumerate(text):
        if character != "{":
            continue
        depth = 0
        quoted = False
        escaped = False
        for end in range(start, len(text)):
            current = text[end]
            if quoted:
                if escaped:
                    escaped = False
                elif current == "\\":
                    escaped = True
                elif current == '"':
                    quoted = False
                continue
            if current == '"':
                quoted = True
            elif current == "{":
                depth += 1
            elif current == "}":
                depth -= 1
                if depth == 0:
                    try:
                        result = json.loads(text[start:end + 1])
                    except json.JSONDecodeError as error:
                        last_error = error
                        break
                    if isinstance(result, dict):
                        return result
                    last_error = ValueError("proposal root must be an object")
                    break
    reason = "model response did not contain one JSON ontology proposal"
    if isinstance(last_error, json.JSONDecodeError):
        reason += f" (invalid JSON at line {last_error.lineno}, column {last_error.colno})"
    raise OntologyProposalError(reason) from last_error


def author_proposal(catalog: SourceCatalog, *, goal: str, clarification: str = "",
                    source_context: str = "", focus_fields: tuple[str, ...] = (),
                    model: Any | None = None) -> tuple[OntologyProposal, dict[str, Any]]:
    """Ask the configured chat provider to map evidence-backed source fields."""
    if not goal.strip() or len(goal) > 2000:
        raise ValueError("goal must contain 1 to 2000 characters")
    if len(source_context) > 4000:
        raise ValueError("source context must not exceed 4000 characters")
    chat = model or CodexCliChat(max_calls=1, timeout=180)
    prompt = f"""Draft a source-agnostic semantic ontology for the stated business goal.
Return only one JSON object with keys ontology_id, ontology_version, entities, derived_measures, relationships, open_questions.
entities is an array; each item has entity_id, label, source_table, table_evidence, fields.
fields is an object keyed by semantic field name. Each value has source_field, meaning, evidence.
Every fields[].source_field must be an actual physical source column listed in the catalog. A calculated value is never a source field. Put a documented calculation only in derived_measures, whose items have measure_id, entity_id, label, source_fields (exact physical field names from that entity), formula_description (plain-language, non-executable), and evidence. Omit unsupported calculations.
relationships is an array; each item has relationship_id, from_entity, from_semantic_field, to_entity, to_semantic_field, hypothesis_id, meaning, evidence.
open_questions is an array of questions that need human clarification. Use only source table/field names and relationship hypothesis IDs in the metadata below. Never invent identifiers, fields, keys, relationships or measures. Copy source identifiers exactly.
Each relationship remains a hypothesis based on observed sample overlap and inferred cardinality. The evidence does not establish semantic truth; preserve that uncertainty in the meaning/evidence. If several source mappings are equally plausible or a field/relationship meaning cannot be grounded after considering the supplied business goal and clarification, leave that mapping unresolved and ask a concise question. Do not ask about detector thresholds, measurement policies, split proportions, reviewer approval decisions, or runtime actions; those belong to the later, explicitly versioned policy/approval workflow and are not ontology fields. The proposal itself is always staged as pending human approval. Never turn a relationship hypothesis into a declared fact. Do not produce SQL, executable code, or actions.
Business goal: {goal}
Human clarification, if provided: {clarification or '(none)'}
Source documentation context (interpret field names using this context, but do not invent undocumented value semantics): {source_context or '(none)'}
Source catalog and sampled statistics (no raw record values; compact and focus fields only): {json.dumps(_authoring_profile_summary(catalog, focus_fields=focus_fields), sort_keys=True, separators=(',', ':'))}"""
    reply = chat.reply([{"role": "user", "content": prompt}])
    try:
        proposal = OntologyProposal.model_validate(_json_object(reply))
    except OntologyProposalError as error:
        setattr(error, "provider_metadata", chat.provider_metadata() if hasattr(chat, "provider_metadata") else None)
        raise
    except ValidationError as error:
        problems = ", ".join(".".join(map(str, item["loc"])) + ":" + item["type"]
                              for item in error.errors(include_input=False))
        rejected = OntologyProposalError("model proposal failed its typed schema at " + problems)
        setattr(rejected, "provider_metadata", chat.provider_metadata() if hasattr(chat, "provider_metadata") else None)
        raise rejected from error
    if proposal.open_questions:
        rejected = OntologyProposalError("clarification required before staging: " + "; ".join(proposal.open_questions))
        setattr(rejected, "provider_metadata", chat.provider_metadata() if hasattr(chat, "provider_metadata") else None)
        raise rejected
    try:
        validate_proposal(proposal, catalog)
        if focus_fields:
            allowed = set(focus_fields)
            outside = sorted({f"{entity.source_table}.{mapping.source_field}"
                for entity in proposal.entities for mapping in entity.fields.values()
                if f"{entity.source_table}.{mapping.source_field}" not in allowed})
            outside.extend(sorted({f"{entity.source_table}.{source_field}"
                for measure in proposal.derived_measures
                for entity in proposal.entities if entity.entity_id == measure.entity_id
                for source_field in measure.source_fields
                if f"{entity.source_table}.{source_field}" not in allowed}))
            outside = sorted(set(outside))
            if outside:
                raise OntologyProposalError("proposal used source fields outside the authoring focus: "
                                            + ", ".join(outside))
    except OntologyProposalError as error:
        setattr(error, "provider_metadata", chat.provider_metadata() if hasattr(chat, "provider_metadata") else None)
        raise
    provider = chat.provider_metadata() if hasattr(chat, "provider_metadata") else {"provider": type(chat).__name__}
    return proposal, provider


def validate_proposal(proposal: OntologyProposal, catalog: SourceCatalog) -> dict[str, str]:
    """Verify every field reference and relationship against measured evidence.

    Returns source-derived cardinality hypotheses. It does not certify the
    business meaning of any field or join.
    """
    tables = {table.name: table for table in catalog.tables}
    hypotheses = {item.hypothesis_id: item for item in catalog.relationship_hypotheses}
    entities = {entity.entity_id: entity for entity in proposal.entities}
    if not entities or len(entities) != len(proposal.entities):
        raise OntologyProposalError("ontology must have uniquely identified entities")
    for entity in proposal.entities:
        table = tables.get(entity.source_table)
        if table is None:
            raise OntologyProposalError(f"entity {entity.entity_id} names an unknown source table")
        known_fields = {field.name for field in table.fields}
        if not entity.fields:
            raise OntologyProposalError(f"entity {entity.entity_id} has no semantically mapped fields")
        for semantic, mapping in entity.fields.items():
            if mapping.source_field not in known_fields:
                raise OntologyProposalError(f"{entity.entity_id}.{semantic} maps to an unknown source field")
            if not mapping.evidence.strip():
                raise OntologyProposalError(f"{entity.entity_id}.{semantic} lacks mapping evidence")
    measure_ids: set[str] = set()
    for measure in proposal.derived_measures:
        entity = entities.get(measure.entity_id)
        if entity is None:
            raise OntologyProposalError(f"derived measure {measure.measure_id} references an unknown entity")
        if measure.measure_id in measure_ids:
            raise OntologyProposalError("derived measure identifiers must be unique")
        measure_ids.add(measure.measure_id)
        mapped_fields = {mapping.source_field for mapping in entity.fields.values()}
        unknown = sorted(set(measure.source_fields) - mapped_fields)
        if unknown:
            raise OntologyProposalError(
                f"derived measure {measure.measure_id} references unmapped physical source fields: "
                + ", ".join(unknown))
        if not measure.evidence.strip():
            raise OntologyProposalError(f"derived measure {measure.measure_id} lacks source evidence")
    cardinalities: dict[str, str] = {}
    seen_hypotheses: set[str] = set()
    for relation in proposal.relationships:
        if relation.from_entity not in entities or relation.to_entity not in entities:
            raise OntologyProposalError(f"relationship {relation.relationship_id} references an unknown entity")
        source_entity, target_entity = entities[relation.from_entity], entities[relation.to_entity]
        try:
            source_field = source_entity.fields[relation.from_semantic_field].source_field
            target_field = target_entity.fields[relation.to_semantic_field].source_field
        except KeyError as error:
            raise OntologyProposalError(f"relationship {relation.relationship_id} references an unknown semantic field") from error
        hypothesis = hypotheses.get(relation.hypothesis_id)
        if hypothesis is None:
            raise OntologyProposalError(f"relationship {relation.relationship_id} cites no measured overlap hypothesis")
        actual = (source_entity.source_table, source_field, target_entity.source_table, target_field)
        expected = (hypothesis.from_table, hypothesis.from_field, hypothesis.to_table, hypothesis.to_field)
        if actual != expected:
            raise OntologyProposalError(f"relationship {relation.relationship_id} does not match its source hypothesis")
        source_profile = tables[hypothesis.from_table]
        source_field_profile = next(field for field in source_profile.fields if field.name == hypothesis.from_field)
        supported = hypothesis.status == "hypothesis_only"
        if hypothesis.proposed_cardinality == "many-to-one":
            supported = supported and hypothesis.source_match_rate >= .8 and hypothesis.target_unique_rate >= .95
        elif hypothesis.proposed_cardinality == "one-to-many":
            supported = supported and source_field_profile.uniqueness_ratio >= .95 and hypothesis.target_match_rate >= .8
        elif hypothesis.proposed_cardinality == "one-to-one":
            supported = (supported and source_field_profile.uniqueness_ratio >= .95
                         and hypothesis.source_match_rate >= .8 and hypothesis.target_unique_rate >= .95)
        else:
            supported = False
        if not supported:
            raise OntologyProposalError(f"relationship {relation.relationship_id} lacks minimum overlap/cardinality evidence")
        if relation.hypothesis_id in seen_hypotheses:
            raise OntologyProposalError("one sample relationship hypothesis cannot support multiple ontology relationships")
        seen_hypotheses.add(relation.hypothesis_id)
        cardinalities[relation.relationship_id] = hypothesis.proposed_cardinality
    return cardinalities


def candidate_record(catalog: SourceCatalog, proposal: OntologyProposal, provider: dict[str, Any],
                     *, goal: str, source_paths: list[str]) -> dict[str, Any]:
    derived = validate_proposal(proposal, catalog)
    ontology_hash = canonical_digest(proposal)
    version_hash = canonical_digest({"source": catalog.source_fingerprint, "ontology": ontology_hash})
    return {"candidate_id": "ontology-" + version_hash[:16], "status": "staged",
        "created_at": datetime.now(timezone.utc).isoformat(), "goal": goal,
        "source_paths": [str(Path(path).resolve()) for path in source_paths],
        "source_fingerprint": catalog.source_fingerprint,
        "catalog": catalog.model_dump(mode="json"), "ontology": proposal.model_dump(mode="json"),
        "ontology_sha256": ontology_hash,
        "version": f"v1+source.sha256.{catalog.source_fingerprint}+ontology.sha256.{ontology_hash}",
        "source_derived_cardinalities": derived,
        "relationship_truth_status": "still a sample-overlap hypothesis; human approval only permits this local review workflow",
        "provider_metadata": provider, "review_only": True,
        "runtime_model_calls": 0, "external_actions": False}


def assert_candidate_fresh(candidate: dict[str, Any], catalog: SourceCatalog) -> None:
    if candidate.get("source_fingerprint") != catalog.source_fingerprint:
        raise OntologyProposalError("source files or schema changed; author, replay, and approve a new ontology")
    if candidate.get("ontology_sha256") != canonical_digest(candidate.get("ontology")):
        raise OntologyProposalError("staged ontology digest is invalid")
    expected = (f"v1+source.sha256.{catalog.source_fingerprint}+ontology.sha256."
                f"{candidate['ontology_sha256']}")
    if candidate.get("version") != expected:
        raise OntologyProposalError("candidate version is not bound to the current source and ontology digests")


def write_json(path: str | Path, value: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, sort_keys=True, indent=2, default=str) + "\n")


__all__ = ["OntologyEntityMap", "OntologyFieldMap", "OntologyProposal", "OntologyProposalError",
           "OntologyRelationshipMap", "assert_candidate_fresh", "author_proposal", "candidate_record",
           "canonical_digest", "validate_proposal", "write_json"]
