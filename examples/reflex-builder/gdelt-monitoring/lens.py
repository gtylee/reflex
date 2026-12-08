"""Explicit, versioned, review-only GDELT coverage majority rule."""
from __future__ import annotations

from datetime import datetime, timedelta
from functools import cache
from hashlib import sha256
import json
from pathlib import Path

from reflex.contracts.schemas import SchemaRegistry
from reflex.contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from reflex.core.models.events import NativeEvent, ObservationEvent, stable_id
from reflex.registry import FunctionRegistry, FunctionSpec

from source import EVENT_TYPE, SCHEMA

POLICY = {
    "policy_kind": "fixed_exploratory_rule", "policy_version": "1",
    "goal": "Review publisher releases where a majority of at least ten GKG records carry ECON_ tags.",
    "minimum_records": 10, "share_cutoff": .5, "comparison": "strictly greater than 1/2",
    "calibration": "none; one contemporaneous release cannot support historical fitting",
    "action": "human review only; no forecast or external action",
}
LENS_ID = "reflex.demo.gdelt-economic-coverage"


@cache
def policy_digest() -> str:
    specification = json.dumps(POLICY, sort_keys=True, separators=(",", ":")).encode()
    return sha256(specification + Path(__file__).read_bytes()
                  + Path(__file__).with_name("source.py").read_bytes()).hexdigest()


def version() -> str:
    return "1." + policy_digest()[:16]


def observation_id(event: NativeEvent) -> str:
    return stable_id(LENS_ID, version(), event.event_id)


def score_payload(event: NativeEvent) -> dict:
    attrs = event.attributes
    if (event.event_type != EVENT_TYPE or event.schema_ref != SCHEMA
            or event.source != "gdelt.gkg.aggregate" or dict(attrs) != dict(event.payload)
            or set(attrs) != {"publisher","record_count","economic_record_count","window_start"}):
        raise ValueError("source event differs from the approved aggregate mapping")
    publisher = attrs["publisher"]
    release = event.event_time
    digest = event.provenance.get("source_archive_sha256","")
    if (not isinstance(publisher,str) or not publisher.strip() or event.entity_ids != (publisher,)
            or event.event_id != stable_id(SCHEMA,release.isoformat(),publisher)
            or datetime.fromisoformat(attrs["window_start"]) != release - timedelta(minutes=15)
            or event.provenance.get("batch_timestamp_utc") != release.isoformat()
            or event.provenance.get("recipe") != "gkg-2.1-web-exact-ECON-prefix-v1"
            or not isinstance(digest,str) or len(digest)!=64 or any(c not in "0123456789abcdef" for c in digest)):
        raise ValueError("aggregate source identity, time or recipe differs from its evidence")
    total, economic = attrs["record_count"], attrs["economic_record_count"]
    ids = event.provenance.get("record_ids")
    if (type(total) is not int or type(economic) is not int
            or not 0 <= economic <= total or total < 1
            or not isinstance(ids, (tuple,list)) or len(ids) != total
            or any(not isinstance(value, str) or not value for value in ids)
            or len(set(ids)) != total):
        raise ValueError("invalid source counts or evidence IDs")
    eligible = total >= POLICY["minimum_records"]
    review = eligible and 2*economic > total
    return {
        "review": review, "abstained": not eligible,
        "publisher": attrs["publisher"], "economic_records": economic, "record_count": total,
        "economic_share": economic/total, "share_cutoff": POLICY["share_cutoff"],
        "reason": ("low support: fewer than ten GKG records" if not eligible
                   else "a majority of records carry an ECON_ tag" if review
                   else "economic tag share does not exceed the illustrative majority threshold"),
        "action": "review" if review else "record",
        "external_action_enabled": False,
    }


def register_schema(registry: SchemaRegistry) -> None:
    schema_id, schema_version = SCHEMA.rsplit("@",1)
    registry.register(schema_id, schema_version, {
        "type": "object", "required": ["publisher","record_count","economic_record_count","window_start"],
        "properties": {"publisher":{"type":"string"},"record_count":{"type":"integer","minimum":1},
                       "economic_record_count":{"type":"integer","minimum":0},
                       "window_start":{"type":"string"}}},
        approved_by="demo-policy-test")


def bind() -> tuple[ReactionDefinition, FunctionRegistry]:
    ref = FunctionRef(function_id=LENS_ID, version=version(), kind="lens")
    reaction = ReactionDefinition(reaction_id="reflex.demo.gdelt-economic-review",
        version=version(), subscriptions=(EVENT_TYPE,),
        nodes=(ReactionNode(node_id="economic-coverage", function=ref,
                            accepts_event_types=(EVENT_TYPE,), input_schema_refs=(SCHEMA,)),),
        max_steps=1, max_emitted_events=1)

    def score(event: NativeEvent, _state: dict):
        return [ObservationEvent(
            event_id=observation_id(event), event_type="observation.gdelt_coverage_review",
            event_time=event.event_time, source=f"lens:{ref.ref}", entity_ids=event.entity_ids,
            parent_event_ids=(event.event_id,), causation_id=event.event_id,
            lens_id=ref.function_id, lens_version=ref.version, subject=event.entity_ids[0],
            provenance={"policy_sha256": policy_digest(),
                        "source_archive_sha256": event.provenance["source_archive_sha256"]},
            payload=score_payload(event),
        )]

    registry = FunctionRegistry()
    registry.register_many((FunctionSpec(ref, score, description=POLICY["goal"],
            deterministic=True, provider="gdelt-monitoring-example",
            provider_version="1", artifact_digest=policy_digest()),))
    return reaction, registry
