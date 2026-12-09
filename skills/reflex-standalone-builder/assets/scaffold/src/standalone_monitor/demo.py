"""Replace this dataset-specific Lens and its offline calibration with yours."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

from .runtime import InvalidEvent, SchemaChange, canonical, digest, evaluate, implementation, Limits
from reflex.contracts import NativeEvent, ReactionDefinition, ReactionNode, FunctionRef
from reflex.core.models.events import stable_id
from reflex.core.models.lenses import LensVersion, LensKind, Observation


class TemperatureLens:
    name = "demo.temperature.1"

    def event(self, row):
        if set(row) != {"id", "timestamp", "temperature"}:
            raise SchemaChange("unexpected fields")
        if (not isinstance(row["id"], str) or type(row["timestamp"]) is not int
                or type(row["temperature"]) not in (int, float)
                or not -100 <= row["temperature"] <= 200):
            raise InvalidEvent("invalid measurement")
        return NativeEvent(event_id=row["id"], event_type="sensor.measurement",
                           event_time=datetime.fromtimestamp(row["timestamp"], tz=timezone.utc),
                           entity_ids=("sensor-A",), source="temperature.jsonl",
                           attributes={"temperature": row["temperature"]})

    def observe(self, event, model, state):
        value = event.attributes["temperature"]
        reference = model["median"]
        return point_observation(self, event, abs(value-reference), {"temperature": value, "reference": reference}, {})


def point_observation(lens, event, score, details, state):
    return Observation(observation_id=stable_id(lens.name, "1", event.event_id),
                       observation_type="threshold_review", lens_id=lens.name, lens_version="1",
                       subject=event.entity_ids[0], window_start=event.event_time, window_end=event.event_time,
                       value={"score": score, "details": details},
                       supporting_event_ids=(event.event_id,), state_snapshot=state)


def definition_documents(lens, feature_names, event_type, version="1"):
    definition = LensVersion(lens_id=lens.name, version=version, kind=LensKind.SQL,
                             description="Deterministic arithmetic threshold (not a SQL query)",
                             feature_schema=feature_names, config={"implementation":"python"})
    reaction = ReactionDefinition(reaction_id="local.review", version="1", subscriptions=(event_type,),
                    nodes=(ReactionNode(node_id="score", function=FunctionRef(function_id=lens.name,
                        version=version, kind="lens"), accepts_event_types=(event_type,),
                        output_schema_refs=("reflex.observation@1.0",)),))
    return {"definition": definition.model_dump(mode="json"), "reaction": reaction.model_dump(mode="json")}


def rows(path: Path):
    with path.open() as stream:
        for line in stream:
            yield json.loads(line)


def analyze(training: Path, holdout: Path, output: Path):
    lens = TemperatureLens()
    ref = [lens.event(row) for row in rows(training)]
    test = [lens.event(row) for row in rows(holdout)]
    if not ref or not test or max(e.event_time for e in ref) >= min(e.event_time for e in test):
        raise ValueError("separate nonempty chronological splits required")
    model = {"median": median([r.attributes["temperature"] for r in ref])}
    spec = {"version": 1, "lens": lens.name, "implementation": implementation(lens), "model": model,
            "threshold": 4, **definition_documents(lens, ("temperature",), "sensor.measurement"), "semantic": {"units": "degrees Celsius", "score": "absolute deviation",
                                            "threshold_basis": "illustrative fixed engineering tolerance"}}
    output.write_bytes(canonical(spec))
    predictions = [json.loads(evaluate(lens, e, spec, {}, Limits())[1]) for e in test]
    return {"artifact": digest(output.read_bytes()), "reference_rows": len(ref), "holdout_rows": len(test),
            "review_count": sum(p["outcome"] == "review" for p in predictions), "predictions": predictions,
            "limitation": "unlabelled demo; review workload, not accuracy"}


def generate(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    for name, start, end, values in (
            ("training", 0, 7, [19, 20, 21, 20, 20, 19, 21]),
            ("holdout", 7, 12, [20, 24, 21, 28, 19])):
        path = directory / (name + ".jsonl")
        with path.open("x") as stream:
            for i, value in zip(range(start, end), values):
                stream.write(json.dumps({"id": f"m{i}", "timestamp": i, "temperature": value}) + "\n")
