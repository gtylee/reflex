"""Replace this dataset-specific Lens and its offline calibration with yours."""
from __future__ import annotations

import json
from pathlib import Path
from statistics import median

from .runtime import Event, InvalidEvent, Observation, SchemaChange, canonical, digest, evaluate, implementation, Limits


class TemperatureLens:
    name = "demo.temperature.1"

    def event(self, row):
        if set(row) != {"id", "timestamp", "temperature"}:
            raise SchemaChange("unexpected fields")
        if (not isinstance(row["id"], str) or type(row["timestamp"]) is not int
                or type(row["temperature"]) not in (int, float)
                or not -100 <= row["temperature"] <= 200):
            raise InvalidEvent("invalid measurement")
        return Event(row["id"], row["timestamp"], {"temperature": row["temperature"]})

    def observe(self, event, model, state):
        value = event.values["temperature"]
        reference = model["median"]
        return Observation(abs(value-reference), {"temperature": value, "reference": reference}, {})


def rows(path: Path):
    with path.open() as stream:
        for line in stream:
            yield json.loads(line)


def analyze(training: Path, holdout: Path, output: Path):
    lens = TemperatureLens()
    ref = [lens.event(row) for row in rows(training)]
    test = [lens.event(row) for row in rows(holdout)]
    if not ref or not test or max(e.timestamp for e in ref) >= min(e.timestamp for e in test):
        raise ValueError("separate nonempty chronological splits required")
    model = {"median": median([r.values["temperature"] for r in ref])}
    spec = {"version": 1, "lens": lens.name, "implementation": implementation(lens), "model": model,
            "threshold": 4, "semantic": {"units": "degrees Celsius", "score": "absolute deviation",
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
