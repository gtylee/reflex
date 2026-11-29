"""Test multivariate multi-horizon signatures against regularized ARX on ETT."""
import argparse
import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path
from urllib.request import urlretrieve

import numpy as np
import torch
from torch import nn


DATA_ROOT = Path("real_data")
RESULTS_ROOT = Path("results")
ETT_BASE = "https://raw.githubusercontent.com/zhouhaoyi/ETDataset/main/ETT-small"
INPUTS = ("HUFL", "HULL", "MUFL", "MULL", "LUFL", "LULL", "OT")
TARGET_INDEX = len(INPUTS) - 1
HORIZONS = (1, 4, 16)
WINDOWS = (16, 64, 256, 512)
CHUNK = 512
WARMUP = 128
DEPTH = 2
REBASE_EVERY = 32
RIDGE_LAMBDAS = (1.0, 10.0, 100.0, 1000.0)
ARX_ORDERS = (1, 4, 16, 32, 64, 128)


def load_dataset(name):
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    path = DATA_ROOT / f"{name}.csv"
    if not path.exists():
        urlretrieve(f"{ETT_BASE}/{name}.csv", path)
    with path.open(newline="") as file:
        rows = list(csv.DictReader(file))
    values = np.asarray([[float(row[field]) for field in INPUTS] for row in rows], dtype=np.float32)
    dates = [datetime.fromisoformat(row["date"]) for row in rows]
    return values, dates, path


def make_paths(segment):
    count = len(segment) // CHUNK
    if count == 0:
        raise ValueError("a split has fewer than 512 observations")
    return segment[:count * CHUNK].reshape(count, CHUNK, len(INPUTS))


def segment_signature(increment):
    level1 = increment
    level2 = np.einsum("bi,bj->bij", increment, increment).reshape(len(increment), -1) / 2.0
    return [level1, level2]


def compose(left, right):
    level1 = left[0] + right[0]
    level2 = left[1] + right[1] + np.einsum("bi,bj->bij", left[0], right[0]).reshape(len(level1), -1)
    return [level1, level2]


def direct_signature(values, start, end, window):
    batch, _, channels = values.shape
    path_dim = channels + 1
    state = [np.zeros((batch, path_dim), dtype=np.float64),
             np.zeros((batch, path_dim * path_dim), dtype=np.float64)]
    for t in range(start + 1, end + 1):
        increment = np.concatenate((np.full((batch, 1), 1.0 / window),
                                    values[:, t] - values[:, t - 1]), axis=-1)
        state = compose(state, segment_signature(increment))
    return np.concatenate(state, axis=-1)


def rolling_features(values, windows=WINDOWS):
    """Compute windowed signatures of (time, six loads, oil temperature)."""
    batch, length, channels = values.shape
    path_dim = channels + 1
    previous = np.concatenate((np.zeros((batch, 1, channels)), values[:, :-1]), axis=1)
    delta = values - previous
    squared_prefix = np.cumsum(delta**2, axis=1)
    per_window = channels + path_dim + path_dim**2 + channels
    features = np.empty((batch, length, channels * 2 + len(windows) * per_window), dtype=np.float32)
    states = {window: [np.zeros((batch, path_dim), dtype=np.float64),
                       np.zeros((batch, path_dim * path_dim), dtype=np.float64)]
              for window in windows}

    for t in range(length):
        row = [values[:, t], delta[:, t]]
        for window in windows:
            if t >= window:
                dropped_data = values[:, t - window + 1] - values[:, t - window]
                dropped = np.concatenate((np.full((batch, 1), 1.0 / window), dropped_data), axis=-1)
                states[window] = compose(segment_signature(-dropped), states[window])
            if t > 0:
                added_data = delta[:, t]
                added = np.concatenate((np.full((batch, 1), 1.0 / window), added_data), axis=-1)
                states[window] = compose(states[window], segment_signature(added))
            start = max(0, t - window + 1)
            if t > 0 and t % REBASE_EVERY == 0:
                states[window] = [np.zeros((batch, path_dim), dtype=np.float64),
                                  np.zeros((batch, path_dim * path_dim), dtype=np.float64)]
                for index in range(start + 1, t + 1):
                    inc = np.concatenate((np.full((batch, 1), 1.0 / window),
                                          values[:, index] - values[:, index - 1]), axis=-1)
                    states[window] = compose(states[window], segment_signature(inc))
            row.append(values[:, start])
            row.extend(states[window])
            row.append(squared_prefix[:, t] - squared_prefix[:, start])
        features[:, t] = np.concatenate(row, axis=-1)

    check_signature_windows(values[:1], features[:1], windows)
    return features


def check_signature_windows(values, features, windows):
    channels = values.shape[-1]
    path_dim = channels + 1
    signature_width = path_dim + path_dim**2
    per_window = channels + signature_width + channels
    for t in (127, 255, 511):
        if t >= values.shape[1]:
            continue
        for index, window in enumerate(windows):
            start = max(0, t - window + 1)
            expected = direct_signature(values, start, t, window)[0]
            offset = channels * 2 + index * per_window + channels
            np.testing.assert_allclose(features[0, t, offset:offset + signature_width],
                                       expected, atol=2e-5, rtol=2e-4)


class MultiHorizonReadout(nn.Module):
    def __init__(self, mean, scale, feature_dim, width=32):
        super().__init__()
        self.register_buffer("mean", mean)
        self.register_buffer("scale", scale)
        self.network = nn.Sequential(nn.Linear(feature_dim, width), nn.Tanh(),
                                     nn.Linear(width, width), nn.Tanh(),
                                     nn.Linear(width, len(HORIZONS)))

    def forward(self, features):
        current_oil_temperature = features[..., TARGET_INDEX:TARGET_INDEX + 1]
        return current_oil_temperature + self.network((features - self.mean) / self.scale)


def horizon_targets(paths, horizon):
    return paths[:, horizon:, TARGET_INDEX] if paths.ndim == 3 else paths[:, horizon:]


def fit_multiscale(train, validation, seed, updates):
    train_features = rolling_features(train)
    validation_features = rolling_features(validation)
    mean = train_features.mean(axis=(0, 1))
    scale = np.maximum(train_features.std(axis=(0, 1)), 1e-5)
    torch.manual_seed(seed)
    model = MultiHorizonReadout(torch.from_numpy(mean), torch.from_numpy(scale),
                                train_features.shape[-1])
    optimizer = torch.optim.AdamW(model.parameters(), lr=.003)
    rng = np.random.default_rng(seed)
    train_x = torch.from_numpy(train_features)
    validation_x = torch.from_numpy(validation_features)
    train_y = torch.from_numpy(train[:, :, TARGET_INDEX])
    validation_y = torch.from_numpy(validation[:, :, TARGET_INDEX])
    best_state, best_update, best_mae = None, None, float("inf")

    for update in range(1, updates + 1):
        rows = rng.integers(len(train), size=48)
        losses = []
        for index, horizon in enumerate(HORIZONS):
            prediction = model(train_x[rows, :-horizon])[..., index]
            target = horizon_targets(train_y[rows], horizon)
            losses.append(torch.nn.functional.smooth_l1_loss(
                prediction[:, WARMUP - 1:], target[:, WARMUP - 1:], beta=.4
            ))
        loss = torch.stack(losses).mean()
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()

        if update % 50 == 0 or update == updates:
            with torch.no_grad():
                maes = []
                for index, horizon in enumerate(HORIZONS):
                    prediction = model(validation_x[:, :-horizon])[..., index]
                    target = horizon_targets(validation_y, horizon)
                    maes.append((prediction[:, WARMUP - 1:] - target[:, WARMUP - 1:]).abs().mean())
                val_mae = float(torch.stack(maes).mean())
            if val_mae < best_mae:
                best_state, best_update, best_mae = {k: v.clone() for k, v in model.state_dict().items()}, update, val_mae

    model.load_state_dict(best_state)
    return model.eval(), best_update, train_features, validation_features


def lag_design(paths, order, horizon, start_time, stride):
    batch, length, channels = paths.shape
    times = np.arange(max(order - 1, start_time), length - horizon, stride)
    indices = times[:, None] - np.arange(order - 1, -1, -1)
    lags = paths[:, indices, :].reshape(-1, order * channels)
    design = np.column_stack((lags, np.ones(len(lags), dtype=np.float32)))
    target = paths[:, times + horizon, TARGET_INDEX].reshape(-1)
    return design, target


def fit_arx(train, validation, horizon):
    best, best_order, best_lambda, best_mae = None, None, None, float("inf")
    for order in ARX_ORDERS:
        train_x, train_y = lag_design(train, order, horizon, WARMUP - 1, stride=1)
        validation_x, validation_y = lag_design(validation, order, horizon, WARMUP - 1, stride=1)
        train_x64 = np.asarray(train_x, dtype=np.float64)
        gram = train_x64.T @ train_x64
        rhs = train_x64.T @ train_y.astype(np.float64)
        regularizer = np.eye(gram.shape[0], dtype=gram.dtype)
        regularizer[-1, -1] = 0.0  # leave the intercept unpenalized
        for penalty in RIDGE_LAMBDAS:
            coefficients = np.linalg.solve(gram + penalty * regularizer, rhs)
            mae = float(np.mean(np.abs(validation_y - validation_x @ coefficients)))
            if mae < best_mae:
                best, best_order, best_lambda, best_mae = coefficients, order, penalty, mae
    return best, best_order, best_lambda


def score_signature(model, features, paths, horizon):
    with torch.inference_mode():
        prediction = model(torch.from_numpy(features[:, :-horizon]))[..., HORIZONS.index(horizon)].numpy()
    target = horizon_targets(paths, horizon)
    return prediction[:, WARMUP - 1:], target[:, WARMUP - 1:]


def score_arx(coefficients, paths, order, horizon):
    design, target = lag_design(paths, order, horizon, WARMUP - 1, stride=1)
    prediction = design @ coefficients
    return prediction, target


def metrics(prediction, target, target_scale):
    error = np.asarray(target, dtype=np.float64) - prediction
    return {"mae_celsius": float(np.abs(error).mean() * target_scale),
            "rmse_celsius": float(np.sqrt(np.square(error).mean()) * target_scale),
            "scored_targets": int(error.size)}


def run_dataset(name, seed, updates):
    print(f"{name}: loading and building paths", flush=True)
    raw, dates, source = load_dataset(name)
    n_train = int(len(raw) * .60)
    n_validation = int(len(raw) * .20)
    val_end = n_train + n_validation
    mean = raw[:n_train].mean(axis=0)
    scale = np.maximum(raw[:n_train].std(axis=0), 1e-5)
    normalized = (raw - mean) / scale
    train = make_paths(normalized[:n_train])
    validation = make_paths(normalized[n_train:val_end])
    test = make_paths(normalized[val_end:])

    print(f"{name}: training multi-horizon signature readout", flush=True)
    model, selected_update, train_features, validation_features = fit_multiscale(
        train, validation, seed, updates
    )
    test_features = rolling_features(test)
    print(f"{name}: selecting validation-tuned ARX models", flush=True)
    results = {}
    plot_data = {"timestamps": {}, "observed": {}, "signature": {}, "arx": {}}
    test_start = val_end
    first_path_dates = dates[test_start:test_start + CHUNK]

    for horizon in HORIZONS:
        signature_pred, signature_target = score_signature(model, test_features, test, horizon)
        signature_metric = metrics(signature_pred, signature_target, float(scale[TARGET_INDEX]))
        coefficients, ar_order, ridge_lambda = fit_arx(train, validation, horizon)
        ar_pred, ar_target = score_arx(coefficients, test, ar_order, horizon)
        ar_metric = metrics(ar_pred, ar_target, float(scale[TARGET_INDEX]))
        results[str(horizon)] = {
            "horizon_steps": horizon,
            "horizon_minutes": horizon * 15,
            "multiwindow_signature_depth2": signature_metric,
            "selected_update": selected_update,
            "selected_arx_order": ar_order,
            "selected_arx_ridge_lambda": ridge_lambda,
            "arx_model_parameters_including_intercept": len(coefficients),
            "multivariate_arx": ar_metric,
        }
        first_times = np.arange(WARMUP - 1, CHUNK - horizon)
        target_mean = float(mean[TARGET_INDEX])
        target_scale = float(scale[TARGET_INDEX])
        plot_data["timestamps"][str(horizon)] = [first_path_dates[i + horizon].isoformat()
                                                   for i in first_times]
        plot_data["observed"][str(horizon)] = (
            test[0, first_times + horizon, TARGET_INDEX] * target_scale + target_mean
        ).tolist()
        plot_data["signature"][str(horizon)] = (
            signature_pred[0] * target_scale + target_mean
        ).tolist()
        plot_data["arx"][str(horizon)] = (
            ar_pred[:len(first_times)] * target_scale + target_mean
        ).tolist()

    return {
        "dataset": name,
        "source_url": f"{ETT_BASE}/{name}.csv",
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "target": "OT (oil temperature); all six load features and past OT values are input channels",
        "sampling_interval": "15 minutes",
        "observations": len(raw),
        "date_start": dates[0].isoformat(),
        "date_end": dates[-1].isoformat(),
        "split": {"chronological_ratio": [0.6, 0.2, 0.2],
                  "train_chunks": len(train), "validation_chunks": len(validation),
                  "test_chunks": len(test), "chunk_length": CHUNK,
                  "non_overlapping_chunks": True,
                  "scoring_start_current_index": WARMUP - 1,
                  "input_channels": list(INPUTS),
                  "discarded_remainders": [n_train % CHUNK, n_validation % CHUNK,
                                            len(raw) - val_end - len(test) * CHUNK]},
        "normalization_train_mean": mean.tolist(),
        "normalization_train_std": scale.tolist(),
        "updates_per_multihorizon_model": updates,
        "signature": {"path_channels_including_time": len(INPUTS) + 1,
                      "depth": DEPTH, "windows": list(WINDOWS),
                      "readout_features": train_features.shape[-1],
                      "parameters": sum(p.numel() for p in model.parameters()),
                      "selected_update": selected_update},
        "horizons": results,
        "plot_data_first_test_chunk": plot_data,
    }


def make_plot(results, path):
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(len(results), len(HORIZONS), figsize=(16, 7),
                             constrained_layout=True, squeeze=False)
    for row, result in enumerate(results):
        data = result["plot_data_first_test_chunk"]
        for col, horizon in enumerate(HORIZONS):
            axis = axes[row, col]
            x = [datetime.fromisoformat(value) for value in data["timestamps"][str(horizon)]]
            axis.plot(x, data["observed"][str(horizon)], label="Observed", linewidth=1.2)
            axis.plot(x, data["signature"][str(horizon)], label="Signature", linewidth=1)
            axis.plot(x, data["arx"][str(horizon)], label="ARX", linewidth=1)
            axis.set_title(f"{result['dataset']} · +{horizon} ({horizon * 15} min)")
            axis.grid(alpha=.25)
            axis.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
            if row == len(results) - 1:
                axis.set_xlabel("Test date")
            if col == 0:
                axis.set_ylabel("Oil temperature (°C)")
            if row == 0 and col == 0:
                axis.legend()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=160)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", nargs="+", default=["ETTm1", "ETTm2"],
                        choices=["ETTm1", "ETTm2"])
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--updates", type=int, default=400)
    parser.add_argument("--out", type=Path, default=RESULTS_ROOT / "multivariate_ett_probe.json")
    parser.add_argument("--plot-out", type=Path,
                        help="optional PNG comparing horizons on the first held-out path")
    args = parser.parse_args()
    if args.updates < 50 or args.updates % 50:
        parser.error("--updates must be a positive multiple of 50")
    torch.set_num_threads(1)
    results = [run_dataset(name, args.seed + index * 100, args.updates)
               for index, name in enumerate(args.datasets)]
    output = {
        "experiment": "multivariate 15-minute transformer oil-temperature prediction",
        "comparison": "depth-2 multi-window path signature versus validation-selected ridge ARX using the same seven observed channels",
        "horizons_steps": list(HORIZONS),
        "arx_candidate_orders": list(ARX_ORDERS),
        "arx_candidate_ridge_lambdas": list(RIDGE_LAMBDAS),
        "arx_train_and_validation_anchor_stride_steps": 1,
        "results": results,
        "caveat": "Two series from the same ETT family; each test split has 27 non-overlapping paths. All models restart at each 512-step path boundary.",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, indent=2) + "\n")
    if args.plot_out:
        make_plot(results, args.plot_out)
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
