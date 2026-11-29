"""Compare one-step models on UCI hourly air-quality sensor readings."""
import argparse
import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path
from urllib.request import urlretrieve
import zipfile

import numpy as np
import torch

from experiment import WARMUP, errors
from signature_probe import (
    evaluate_recurrent,
    evaluate_signature,
    fit_recurrent,
    fit_signature,
    path_signature_features,
    baseline_scores,
)
from signature_windows import score as score_windows, train_readout


DATA_ROOT = Path("real_data")
RESULTS_ROOT = Path("results")
DATA_URL = "https://archive.ics.uci.edu/static/public/360/air+quality.zip"
CSV_NAME = "AirQualityUCI.csv"
TARGET_INDEX = 3  # PT08.S1(CO): metal-oxide sensor response, not reference CO.
TARGET_NAME = "PT08.S1(CO)"
CHUNK = 128
STRIDE = 128
WINDOWS = (8, 16, 32, 64, 128)
DEPTH = 3
UPDATES = 400


def load_air_quality():
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    archive = DATA_ROOT / "air_quality.zip"
    if not archive.exists():
        urlretrieve(DATA_URL, archive)
    with zipfile.ZipFile(archive) as zipped:
        raw = zipped.read(CSV_NAME).decode("latin-1").splitlines()
    rows = list(csv.reader(raw, delimiter=";"))
    dates, values = [], []
    for row in rows[1:]:
        if len(row) <= TARGET_INDEX or not row[0].strip() or not row[1].strip():
            continue
        dates.append(datetime.strptime(f"{row[0]} {row[1]}", "%d/%m/%Y %H.%M.%S"))
        values.append(float(row[TARGET_INDEX].strip().replace(",", ".")))
    return np.asarray(values, dtype=np.float32), dates, archive


def clean_chunk_paths(segment, global_start):
    paths, starts = [], []
    for start in range(0, len(segment) - CHUNK + 1, STRIDE):
        path = segment[start:start + CHUNK]
        if np.all(path != -200):
            paths.append(path)
            starts.append(global_start + start)
    if not paths:
        raise ValueError("no complete, missing-free chunks in a chronological split")
    return np.asarray(paths, dtype=np.float32), starts


def original_units(metric, scale):
    return {key: value * scale for key, value in metric.items()}


def run(seed, updates):
    values, dates, archive = load_air_quality()
    n_train = int(len(values) * .60)
    n_validation = int(len(values) * .20)
    n_validation_end = n_train + n_validation

    train_raw = values[:n_train]
    observed_train = train_raw[train_raw != -200]
    mean = float(observed_train.mean())
    scale = float(observed_train.std())
    train_paths_raw, train_starts = clean_chunk_paths(values[:n_train], 0)
    validation_paths_raw, validation_starts = clean_chunk_paths(
        values[n_train:n_validation_end], n_train
    )
    test_paths_raw, test_starts = clean_chunk_paths(values[n_validation_end:], n_validation_end)
    train_paths = (train_paths_raw - mean) / max(scale, 1e-6)
    validation_paths = (validation_paths_raw - mean) / max(scale, 1e-6)
    test_paths = (test_paths_raw - mean) / max(scale, 1e-6)

    baseline, alpha, ar_order = baseline_scores(train_paths, validation_paths, test_paths)
    baseline_metrics = {
        label: original_units(errors(test_paths[:, WARMUP:], prediction[:, WARMUP - 1:]), scale)
        for label, prediction in baseline.items()
    }

    multiscale, multi_update, _, _ = train_readout(
        train_paths, validation_paths, seed + 3, updates, DEPTH, WINDOWS, True
    )
    multi_metric, multi_prediction, _ = score_windows(
        multiscale, test_paths, DEPTH, WINDOWS, True
    )
    multi_metric = original_units(multi_metric, scale)

    recurrent, recurrent_update = fit_recurrent(
        train_paths, validation_paths, seed + 1, updates, torch.device("cpu")
    )
    recurrent_prediction = evaluate_recurrent(recurrent, test_paths, torch.device("cpu"))
    recurrent_metric = original_units(
        errors(test_paths[:, WARMUP:], recurrent_prediction[:, WARMUP - 1:]), scale
    )

    global_signature, global_update, _, _, _, _ = fit_signature(
        train_paths, validation_paths, seed + 4, updates, torch.device("cpu"), DEPTH
    )
    global_features = path_signature_features(test_paths, DEPTH)
    global_prediction = evaluate_signature(global_signature, global_features, torch.device("cpu"))
    global_metric = original_units(
        errors(test_paths[:, WARMUP:], global_prediction[:, WARMUP - 1:]), scale
    )

    scores = {
        "multiscale_signature_depth3_plus_variation": {
            **multi_metric, "selected_update": multi_update,
            "parameters": sum(p.numel() for p in multiscale.parameters()),
        },
        "recurrent_lens": {
            **recurrent_metric, "selected_update": recurrent_update,
            "parameters": sum(p.numel() for p in recurrent.parameters()),
        },
        "global_signature_depth3": {
            **global_metric, "selected_update": global_update,
            "parameters": sum(p.numel() for p in global_signature.parameters()),
        },
        **baseline_metrics,
    }
    plot_data = {
        "timestamps": [dates[i].isoformat() for i in range(test_starts[0] + WARMUP,
                                                            test_starts[0] + CHUNK)],
        "observed": test_paths_raw[0, WARMUP:].tolist(),
        "multiscale_signature": (multi_prediction[0, WARMUP - 1:] * scale + mean).tolist(),
        "recurrent_lens": (recurrent_prediction[0, WARMUP - 1:] * scale + mean).tolist(),
        "AR": (baseline["AR"][0, WARMUP - 1:] * scale + mean).tolist(),
        "persistence": (baseline["Persistence_EWMA"][0, WARMUP - 1:] * scale + mean).tolist(),
    }
    return {
        "dataset": "UCI Air Quality",
        "source_url": DATA_URL,
        "local_archive": str(archive),
        "source_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "target": TARGET_NAME,
        "target_description": "raw PT08.S1 metal-oxide sensor response; reference CO is not used",
        "sampling_interval": "one hour",
        "observations_with_timestamp": len(values),
        "date_start": dates[0].isoformat(),
        "date_end": dates[-1].isoformat(),
        "missing_sentinel": -200,
        "missing_target_count": int(np.sum(values == -200)),
        "missing_target_fraction": float(np.mean(values == -200)),
        "preprocessing": "No interpolation. Keep only complete 128-hour non-overlapping chunks within each chronological split.",
        "split": {
            "chronological_ratio": [0.6, 0.2, 0.2],
            "train_chunks": len(train_paths),
            "validation_chunks": len(validation_paths),
            "test_chunks": len(test_paths),
            "chunk_length": CHUNK,
            "stride": STRIDE,
            "scored_targets_per_chunk": CHUNK - WARMUP,
            "total_scored_targets": len(test_paths) * (CHUNK - WARMUP),
            "test_chunk_start_indices": test_starts,
        },
        "normalization": {"training_observed_mean": mean, "training_observed_std": scale},
        "selected_ar_order": ar_order,
        "selected_ewma_alpha": alpha,
        "updates_per_neural_model": updates,
        "scores_sensor_units": scores,
        "plot_data_first_test_chunk": plot_data,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--updates", type=int, default=UPDATES)
    parser.add_argument("--out", type=Path, default=RESULTS_ROOT / "noisy_air_probe.json")
    parser.add_argument("--plot-out", type=Path,
                        help="optional PNG for the first held-out complete chunk")
    args = parser.parse_args()
    if args.updates < 50 or args.updates % 50:
        parser.error("--updates must be a positive multiple of 50")
    torch.set_num_threads(1)
    result = run(args.seed, args.updates)
    output = {
        "experiment": "one-step forecasting on hourly UCI air-quality sensor responses",
        "model_protocol": "all neural models trained from scratch; AR order and EWMA alpha selected on validation",
        "warmup_predictions_not_scored": WARMUP,
        "random_seed": args.seed,
        "result": result,
        "caveat": "The UCI series is short and has sensor outages. Metrics cover only complete, observed, non-overlapping chunks; this pilot is narrower than the ETT runs.",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, indent=2) + "\n")
    if args.plot_out:
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt

        data = result["plot_data_first_test_chunk"]
        x = [datetime.fromisoformat(value) for value in data["timestamps"]]
        fig, axis = plt.subplots(figsize=(13, 5), constrained_layout=True)
        axis.plot(x, data["observed"], label="Observed sensor response", linewidth=1.2)
        axis.plot(x, data["multiscale_signature"], label="Multi-window signature", linewidth=1)
        axis.plot(x, data["recurrent_lens"], label="Recurrent lens", linewidth=1)
        axis.plot(x, data["AR"], label=f"AR({result['selected_ar_order']})", linewidth=1)
        axis.plot(x, data["persistence"], label="Persistence", linewidth=1, alpha=.8)
        axis.set_title("UCI air-quality sensor — first held-out complete chunk")
        axis.set_ylabel("PT08.S1(CO) sensor response")
        axis.set_xlabel("Date (hourly observations)")
        axis.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
        axis.grid(alpha=.25)
        axis.legend(ncol=3)
        args.plot_out.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(args.plot_out, dpi=160)
        plt.close(fig)
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
