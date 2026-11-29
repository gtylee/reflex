"""Run the REFLEX signature comparison on real transformer oil-temperature data."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from urllib.request import urlretrieve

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
ETT_BASE = "https://raw.githubusercontent.com/zhouhaoyi/ETDataset/main/ETT-small"
WINDOWS = (8, 16, 32, 64, 128, 256, 512)
CHUNK = 512
UPDATES = 400


def load_ett(name):
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    path = DATA_ROOT / f"{name}.csv"
    if not path.exists():
        urlretrieve(f"{ETT_BASE}/{name}.csv", path)
    with path.open(newline="") as file:
        rows = list(csv.DictReader(file))
    values = np.asarray([float(row["OT"]) for row in rows], dtype=np.float32)
    dates = [row["date"] for row in rows]
    return values, dates, path


def paths_from_segment(segment):
    count = len(segment) // CHUNK
    if count == 0:
        raise ValueError(f"segment has {len(segment)} observations, fewer than {CHUNK}")
    return segment[:count * CHUNK].reshape(count, CHUNK)


def original_units(metric, scale):
    return {key: value * scale for key, value in metric.items()}


def forecast_metrics(model, values, scale, kind, device="cpu"):
    if kind == "recurrent":
        prediction = evaluate_recurrent(model, values, torch.device(device))
    elif kind == "global_signature":
        features = path_signature_features(values, depth=4)
        prediction = evaluate_signature(model, features, torch.device(device))
    elif kind == "multiscale_signature":
        metric, prediction, _ = score_windows(model, values, depth=3,
                                              windows=WINDOWS, include_variation=True)
        return original_units(metric, scale), prediction
    else:
        raise ValueError(kind)
    metric = errors(values[:, WARMUP:], prediction[:, WARMUP - 1:])
    return original_units(metric, scale), prediction


def run_dataset(name, seed, updates, plot_data):
    values, dates, source_path = load_ett(name)
    n_train = int(len(values) * .60)
    n_validation = int(len(values) * .20)
    n_validation_end = n_train + n_validation
    train_raw = values[:n_train]
    validation_raw = values[n_train:n_validation_end]
    test_raw = values[n_validation_end:]

    mean = float(train_raw.mean())
    scale = float(train_raw.std())
    normalized = (values - mean) / max(scale, 1e-6)
    train_paths = paths_from_segment(normalized[:n_train])
    validation_paths = paths_from_segment(normalized[n_train:n_validation_end])
    test_paths = paths_from_segment(normalized[n_validation_end:])

    baseline, alpha, ar_order = baseline_scores(train_paths, validation_paths, test_paths)
    baseline_metrics = {
        label: original_units(errors(test_paths[:, WARMUP:], prediction[:, WARMUP - 1:]), scale)
        for label, prediction in baseline.items()
    }

    torch.manual_seed(seed)
    multiscale, multi_update, _, _ = train_readout(
        train_paths, validation_paths, seed + 3, updates, 3, WINDOWS, True
    )
    multiscale_metrics, multi_prediction = forecast_metrics(
        multiscale, test_paths, scale, "multiscale_signature"
    )

    torch.manual_seed(seed)
    recurrent, recurrent_update = fit_recurrent(
        train_paths, validation_paths, seed + 1, updates, torch.device("cpu")
    )
    recurrent_metrics, recurrent_prediction = forecast_metrics(
        recurrent, test_paths, scale, "recurrent"
    )

    torch.manual_seed(seed)
    global_signature, global_update, _, _, _, _ = fit_signature(
        train_paths, validation_paths, seed + 4, updates, torch.device("cpu"), 4
    )
    global_metrics, global_prediction = forecast_metrics(
        global_signature, test_paths, scale, "global_signature"
    )

    scores = {
        "multiscale_signature_depth3_plus_variation": {
            **multiscale_metrics, "selected_update": multi_update,
            "parameters": sum(p.numel() for p in multiscale.parameters()),
        },
        "recurrent_lens": {
            **recurrent_metrics, "selected_update": recurrent_update,
            "parameters": sum(p.numel() for p in recurrent.parameters()),
        },
        "global_signature_depth4": {
            **global_metrics, "selected_update": global_update,
            "parameters": sum(p.numel() for p in global_signature.parameters()),
        },
        **baseline_metrics,
    }
    plot_data.append({
        "dataset": name,
        "dates": dates[n_validation_end + WARMUP:n_validation_end + WARMUP + CHUNK - WARMUP],
        "actual": (test_paths[0, WARMUP:] * scale + mean).tolist(),
        "multiscale_signature": (multi_prediction[0, WARMUP - 1:] * scale + mean).tolist(),
        "recurrent_lens": (recurrent_prediction[0, WARMUP - 1:] * scale + mean).tolist(),
        "global_signature": (global_prediction[0, WARMUP - 1:] * scale + mean).tolist(),
        "AR": (baseline["AR"][0, WARMUP - 1:] * scale + mean).tolist(),
        "persistence": (baseline["Persistence_EWMA"][0, WARMUP - 1:] * scale + mean).tolist(),
    })
    return {
        "dataset": name,
        "source_url": f"{ETT_BASE}/{name}.csv",
        "local_file": str(source_path),
        "source_sha256": hashlib.sha256(source_path.read_bytes()).hexdigest(),
        "target": "OT (oil temperature), univariate input",
        "sampling_interval": "15 minutes",
        "observations": len(values),
        "date_start": dates[0],
        "date_end": dates[-1],
        "split": {
            "chronological_ratio": [0.6, 0.2, 0.2],
            "train_range": [dates[0], dates[n_train - 1]],
            "validation_range": [dates[n_train], dates[n_validation_end - 1]],
            "test_range": [dates[n_validation_end], dates[-1]],
            "chunk_length": CHUNK,
            "non_overlapping_chunks": True,
            "train_chunks": len(train_paths),
            "validation_chunks": len(validation_paths),
            "test_chunks": len(test_paths),
            "scored_targets_per_chunk": CHUNK - WARMUP,
            "total_scored_targets": len(test_paths) * (CHUNK - WARMUP),
            "discarded_remainders": {
                "train": n_train % CHUNK,
                "validation": n_validation % CHUNK,
                "test": len(test_raw) % CHUNK,
            },
        },
        "normalization": {"training_mean_celsius": mean, "training_std_celsius": scale},
        "selected_ar_order": ar_order,
        "selected_ewma_alpha": alpha,
        "updates_per_neural_model": updates,
        "scores_celsius": scores,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", nargs="+", default=["ETTm1", "ETTm2"],
                        choices=["ETTm1", "ETTm2"])
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--updates", type=int, default=UPDATES)
    parser.add_argument("--out", type=Path, default=RESULTS_ROOT / "real_ett_probe.json")
    parser.add_argument("--plot-out", type=Path,
                        help="optional PNG comparing forecasts on the first held-out 512-step path")
    args = parser.parse_args()
    if args.updates < 50 or args.updates % 50:
        parser.error("--updates must be a positive multiple of 50")
    torch.set_num_threads(1)
    plot_data = []
    results = [run_dataset(name, args.seed + index * 100, args.updates, plot_data)
               for index, name in enumerate(args.datasets)]
    output = {
        "experiment": "univariate one-step forecasting on real ETT oil-temperature data",
        "method": "train from scratch; train/validation/test are chronological and disjoint",
        "window_definition": "non-overlapping 512-observation paths; each path starts with a fresh model state",
        "warmup_predictions_not_scored": WARMUP,
        "results": results,
        "caveat": "ETTm1 and ETTm2 are two transformer series from the same dataset family, not a broad cross-domain benchmark.",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, indent=2) + "\n")
    if args.plot_out:
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
        from datetime import datetime

        fig, axes = plt.subplots(len(plot_data), 1, figsize=(13, 4.2 * len(plot_data)),
                                 constrained_layout=True, squeeze=False)
        series_names = ["actual", "multiscale_signature", "recurrent_lens", "AR", "persistence"]
        labels = {"actual": "Observed OT", "multiscale_signature": "Multi-window signature",
                  "recurrent_lens": "Recurrent lens", "AR": "Validation-selected AR",
                  "persistence": "Persistence"}
        for axis, item in zip(axes[:, 0], plot_data):
            x = [datetime.fromisoformat(value) for value in item["dates"]]
            for key in series_names:
                axis.plot(x, item[key], label=labels[key], linewidth=1.1 if key != "actual" else 1.5,
                          alpha=.9)
            axis.set_title(f"{item['dataset']} — first held-out path, scored region")
            axis.set_ylabel("Oil temperature (°C)")
            axis.grid(alpha=.25)
            axis.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
            axis.legend(ncol=3, loc="upper left")
        axes[-1, 0].set_xlabel("2018, 15-minute observations")
        args.plot_out.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(args.plot_out, dpi=160)
        plt.close(fig)
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
