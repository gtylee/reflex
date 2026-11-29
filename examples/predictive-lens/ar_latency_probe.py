"""Benchmark batch-one AR streaming updates for the selected real-data orders."""
import json
import platform
import time
from pathlib import Path

import numpy as np

from experiment import ar_fit
from real_signature_probe import load_ett, paths_from_segment


SIZES = (1_000, 10_000, 100_000, 1_000_000)
SAMPLES = 256


class ARState:
    def __init__(self, coefficients):
        self.coefficients = np.asarray(coefficients, dtype=np.float64)
        self.history = np.zeros(len(coefficients) - 1, dtype=np.float64)

    def update(self, value):
        if len(self.history) > 1:
            self.history[:-1] = self.history[1:]
        self.history[-1] = float(value)
        return float(self.history @ self.coefficients[:-1] + self.coefficients[-1])


def benchmark(values, coefficients):
    state = ARState(coefficients)
    sequence = np.resize(values, SIZES[-1] + SAMPLES * len(SIZES))
    consumed = 0
    checkpoints = []
    for end in SIZES:
        while consumed < end:
            state.update(sequence[consumed])
            consumed += 1
        durations = []
        for _ in range(SAMPLES):
            started = time.perf_counter_ns()
            state.update(sequence[consumed])
            durations.append((time.perf_counter_ns() - started) / 1e3)
            consumed += 1
        checkpoints.append({
            "observations": end,
            "next_update_p50_us": float(np.median(durations)),
            "next_update_p95_us": float(np.percentile(durations, 95)),
            "per_stream_history_state_bytes": state.history.nbytes,
        })
    return checkpoints


def main():
    result_path = Path("results/real_ett_probe.json")
    results = json.loads(result_path.read_text())
    for dataset in results["results"]:
        values, _, _ = load_ett(dataset["dataset"])
        n_train = int(len(values) * .60)
        train_raw = values[:n_train]
        mean = float(train_raw.mean())
        scale = float(train_raw.std())
        normalized = (values - mean) / max(scale, 1e-6)
        train_paths = paths_from_segment(normalized[:n_train])
        test_start = int(len(values) * .80)
        order = dataset["selected_ar_order"]
        coefficients = ar_fit(train_paths, order)
        dataset["ar_streaming_latency"] = {
            "order": order,
            "device": "CPU",
            "runtime": {"python": platform.python_version(), "platform": platform.platform(),
                        "numpy": np.__version__},
            "samples_per_checkpoint": SAMPLES,
            "includes": "shift of lag buffer and one float64 dot product plus intercept",
            "timing_excludes": "coefficient fitting, data generation, and logging",
            "state_bytes_excludes": "Python object overhead and shared coefficient storage",
            "coefficient_count_including_intercept": len(coefficients),
            "shared_coefficient_bytes_float64": coefficients.nbytes,
            "timing_input_note": "The normalized real series is cycled to advance the state to long history checkpoints; timing measures update cost only.",
            "checkpoints": benchmark(normalized[test_start:], coefficients),
        }
    result_path.write_text(json.dumps(results, indent=2) + "\n")
    for dataset in results["results"]:
        summary = dataset["ar_streaming_latency"]
        print(dataset["dataset"], "AR", summary["order"],
              "state", summary["checkpoints"][0]["per_stream_history_state_bytes"], "B",
              "p50", [round(row["next_update_p50_us"], 3) for row in summary["checkpoints"]])


if __name__ == "__main__":
    main()
