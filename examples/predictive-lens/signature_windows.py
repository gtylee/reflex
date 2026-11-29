"""Try basepoint-aware, multi-scale trailing path-signature features."""
import argparse
import copy
import json
import platform
from pathlib import Path
import time

import numpy as np
import torch
from torch import nn

from data import series
from experiment import WARMUP, ar_fit, ar_forecast, errors, ewma
from signature_probe import SignatureReadout, baseline_scores, standardized_signature


WINDOWS = (32, 64, 128, 256, 512)
REBASE_EVERY = 32


def segment_signature(increment, depth):
    levels = []
    current = increment
    for order in range(1, depth + 1):
        if order == 1:
            current = increment
        else:
            current = np.einsum("bi,bj->bij", current, increment).reshape(len(increment), -1) / order
        levels.append(current)
    return levels


def compose(left, right, depth):
    batch = left[0].shape[0] if depth else right[0].shape[0]
    one = np.ones((batch, 1), dtype=np.float64)
    result = []
    for order in range(1, depth + 1):
        level = np.zeros((batch, 2**order), dtype=np.float64)
        for left_order in range(order + 1):
            right_order = order - left_order
            left_level = one if left_order == 0 else left[left_order - 1]
            right_level = one if right_order == 0 else right[right_order - 1]
            level += np.einsum("bi,bj->bij", left_level, right_level).reshape(batch, -1)
        result.append(level)
    return result


def rebuild_window_signature(values, start, end, depth, window):
    """Rebuild a bounded signature after periodic refresh of a rolling state."""
    batch = values.shape[0]
    state = [np.zeros((batch, 2**order), dtype=np.float64)
             for order in range(1, depth + 1)]
    for t in range(start + 1, end + 1):
        increment = np.stack((np.full(batch, 1.0 / window),
                              values[:, t] - values[:, t - 1]), axis=-1)
        state = compose(state, segment_signature(increment, depth), depth)
    return state


def rolling_signature_features(values, depth, windows=WINDOWS, include_variation=False):
    """Compute x, dx, local basepoints and signatures over trailing windows."""
    batch, length = values.shape
    previous = np.concatenate((np.zeros((batch, 1)), values[:, :-1]), axis=1)
    delta = values - previous
    per_window = 1 + sum(2**k for k in range(1, depth + 1)) + int(include_variation)
    features = np.empty((batch, length, 2 + len(windows) * per_window), dtype=np.float32)
    states = {window: [np.zeros((batch, 2**order), dtype=np.float64)
                       for order in range(1, depth + 1)] for window in windows}
    squared_increment_prefix = np.cumsum(delta**2, axis=1) if include_variation else None

    for t in range(length):
        row = [values[:, t:t+1], delta[:, t:t+1]]
        for window in windows:
            if t >= window:
                dropped = np.stack((np.full(batch, 1.0 / window),
                                    values[:, t-window+1] - values[:, t-window]), axis=-1)
                states[window] = compose(segment_signature(-dropped, depth), states[window], depth)
            if t > 0:
                added = np.stack((np.full(batch, 1.0 / window), delta[:, t]), axis=-1)
                states[window] = compose(states[window], segment_signature(added, depth), depth)
            start = max(0, t - window + 1)
            if t > 0 and t % REBASE_EVERY == 0:
                states[window] = rebuild_window_signature(values, start, t, depth, window)
            row.append(values[:, start:start+1])
            row.extend(states[window])
            if include_variation:
                variation = squared_increment_prefix[:, t] - squared_increment_prefix[:, start]
                row.append(variation[:, None])
        features[:, t] = np.concatenate(row, axis=-1)
    return features


def direct_window_signature(values, start, end, depth, window):
    """Rebuild one interval from its increments, for checking the rolling update."""
    state = [np.zeros((1, 2**order), dtype=np.float64) for order in range(1, depth + 1)]
    for t in range(start + 1, end + 1):
        increment = np.array([[1.0 / window, values[t] - values[t - 1]]], dtype=np.float64)
        state = compose(state, segment_signature(increment, depth), depth)
    return np.concatenate(state, axis=-1)[0]


def check_window_updates(values, features, depth, windows=WINDOWS, include_variation=False):
    for t in [t for t in [63, 128, 255, 511] if t < features.shape[1]]:
        for window in windows:
            start = max(0, t - window + 1)
            local = direct_window_signature(values, start, t, depth, window)
            offset = 2
            for earlier in windows:
                offset += 1
                width = sum(2**order for order in range(1, depth + 1))
                if earlier == window:
                    np.testing.assert_allclose(features[0, t, offset:offset+width], local,
                                               atol=1e-5, rtol=1e-4)
                    break
                offset += width + int(include_variation)


class MultiscaleSignatureState:
    """Single-stream online state for the bounded multi-window features."""

    def __init__(self, depth, windows, include_variation):
        self.depth = depth
        self.windows = windows
        self.include_variation = include_variation
        self.capacity = max(windows)
        self.history = np.zeros(self.capacity, dtype=np.float64)
        self.head = 0
        self.count = 0
        self.total = 0
        self.signatures = {
            window: [np.zeros((1, 2**order), dtype=np.float64)
                     for order in range(1, depth + 1)]
            for window in windows
        }
        self.variations = {window: 0.0 for window in windows}

    def _recent(self, offset):
        return self.history[(self.head - 1 - offset) % self.capacity]

    def _ordered_history(self, length):
        indices = (self.head - length + np.arange(length)) % self.capacity
        return self.history[indices].copy()

    def _rebuild(self, window, path):
        values = path.reshape(1, -1)
        self.signatures[window] = rebuild_window_signature(
            values, 0, values.shape[1] - 1, self.depth, window
        )
        if self.include_variation:
            self.variations[window] = float(np.square(np.diff(path)).sum())

    def update(self, value):
        current = float(value)
        previous = self._recent(0) if self.count else 0.0
        delta = current - previous
        event_index = self.total
        row = [np.array([[current, delta]], dtype=np.float64)]

        for window in self.windows:
            if self.count >= window:
                dropped_delta = self._recent(window - 2) - self._recent(window - 1)
                dropped = np.array([[1.0 / window, dropped_delta]], dtype=np.float64)
                self.signatures[window] = compose(
                    segment_signature(-dropped, self.depth), self.signatures[window], self.depth
                )
                if self.include_variation:
                    self.variations[window] -= dropped_delta**2
            if event_index > 0:
                added = np.array([[1.0 / window, delta]], dtype=np.float64)
                self.signatures[window] = compose(
                    self.signatures[window], segment_signature(added, self.depth), self.depth
                )
                if self.include_variation:
                    self.variations[window] += delta**2

        self.history[self.head] = current
        self.head = (self.head + 1) % self.capacity
        self.count = min(self.count + 1, self.capacity)
        self.total += 1

        for window in self.windows:
            length = min(window, self.count)
            if event_index > 0 and event_index % REBASE_EVERY == 0:
                self._rebuild(window, self._ordered_history(length))
            row.append(np.array([[self._recent(length - 1)]], dtype=np.float64))
            row.extend(self.signatures[window])
            if self.include_variation:
                row.append(np.array([[self.variations[window]]], dtype=np.float64))

        return np.concatenate(row, axis=-1).astype(np.float32)

    def numeric_state_bytes(self):
        history_bytes = self.history.nbytes
        signature_bytes = sum(level.nbytes for levels in self.signatures.values() for level in levels)
        variation_bytes = 8 * len(self.variations) if self.include_variation else 0
        return history_bytes + signature_bytes + variation_bytes


def check_streaming_features(values, depth, windows, include_variation):
    batch_features = rolling_signature_features(values, depth, windows, include_variation)
    stream = MultiscaleSignatureState(depth, windows, include_variation)
    online_features = np.concatenate([stream.update(value) for value in values[0]], axis=0)
    np.testing.assert_allclose(online_features, batch_features[0], atol=1e-5, rtol=1e-4)
    return float(np.max(np.abs(online_features - batch_features[0])))


def benchmark_streaming_updates(model, seed, depth, windows, include_variation,
                                sizes, samples=256):
    sizes = tuple(sorted(set(sizes)))
    values, _ = series(seed, 1, sizes[-1] + samples * len(sizes))
    state = MultiscaleSignatureState(depth, windows, include_variation)
    model.eval()
    outputs = []
    consumed = 0
    with torch.inference_mode():
        for end in sizes:
            while consumed < end:
                state.update(values[0, consumed])
                consumed += 1
                if consumed % 100_000 == 0:
                    print(f"stream benchmark ingested {consumed:,} observations", flush=True)
            durations = []
            for _ in range(samples):
                started = time.perf_counter_ns()
                features = state.update(values[0, consumed])
                model(torch.from_numpy(features))
                durations.append((time.perf_counter_ns() - started) / 1e3)
                consumed += 1
            outputs.append({"observations": end,
                            "next_update_p50_us": float(np.median(durations)),
                            "next_update_p95_us": float(np.percentile(durations, 95)),
                            "numeric_state_bytes": state.numeric_state_bytes()})
    return outputs


def train_readout(train, validation, seed, updates, depth, windows, include_variation):
    train_features = rolling_signature_features(train, depth, windows, include_variation)
    validation_features = rolling_signature_features(validation, depth, windows, include_variation)
    check_window_updates(train[0], train_features[:1], depth, windows, include_variation)
    mean, scale = standardized_signature(train_features)
    model = SignatureReadout(train_features.shape[-1], mean, scale)
    torch.manual_seed(seed)
    for module in model.network:
        if isinstance(module, nn.Linear):
            module.reset_parameters()
    optimizer = torch.optim.AdamW(model.parameters(), lr=.003)
    rng = np.random.default_rng(seed)
    train_x = torch.from_numpy(train_features)
    val_x = torch.from_numpy(validation_features)
    train_y = torch.from_numpy(train[:, 1:]).unsqueeze(-1)
    val_y = torch.from_numpy(validation[:, 1:]).unsqueeze(-1)
    best, best_update, best_mae = None, None, float("inf")
    for update in range(1, updates + 1):
        rows = rng.integers(len(train), size=48)
        prediction = model(train_x[rows, :-1])
        loss = torch.nn.functional.smooth_l1_loss(
            prediction[:, WARMUP-1:].contiguous(), train_y[rows, WARMUP-1:].contiguous(), beta=.4
        )
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.)
        optimizer.step()
        if update % 50 == 0 or update == updates:
            with torch.no_grad():
                validation_prediction = model(val_x[:, :-1])
                mae = float((validation_prediction[:, WARMUP-1:] - val_y[:, WARMUP-1:]).abs().mean())
            if mae < best_mae:
                best, best_update, best_mae = copy.deepcopy(model.state_dict()), update, mae
    model.load_state_dict(best)
    return model.eval(), best_update, train_features, validation_features


def score(model, values, depth, windows, include_variation):
    features = rolling_signature_features(values[:, :-1], depth, windows, include_variation)
    with torch.inference_mode():
        prediction = model(torch.from_numpy(features)).squeeze(-1).numpy()
    truth = values[:, WARMUP:]
    return errors(truth, prediction[:, WARMUP-1:]), prediction, features


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--updates", type=int, default=400)
    parser.add_argument("--depths", nargs="+", type=int, default=[2, 3])
    parser.add_argument("--windows", nargs="+", type=int, default=list(WINDOWS))
    parser.add_argument("--include-variation", action="store_true",
                        help="append per-window realized squared variation features")
    parser.add_argument("--benchmark-sizes", nargs="+", type=int, default=[],
                        help="benchmark single-stream next-update latency after these history lengths")
    parser.add_argument("--benchmark-samples", type=int, default=256)
    parser.add_argument("--out", type=Path, default=Path("results/signature_windows.json"))
    args = parser.parse_args()
    if args.updates < 50 or args.updates % 50:
        parser.error("--updates must be a positive multiple of 50")
    if any(depth not in [2, 3] for depth in args.depths):
        parser.error("Supported depths are 2 and 3")
    if not args.windows or any(window < 2 or window > 512 for window in args.windows):
        parser.error("--windows values must be between 2 and 512")
    windows = tuple(sorted(set(args.windows)))
    if args.benchmark_sizes and (any(size < 1 for size in args.benchmark_sizes)
                                 or args.benchmark_samples < 1):
        parser.error("benchmark sizes and sample count must be positive")
    torch.set_num_threads(1)
    seeds = {name: args.seed + offset for offset, name in enumerate(["train", "validation", "test"])}
    train, _ = series(seeds["train"], 80, 512)
    validation, _ = series(seeds["validation"], 16, 512)
    test, _ = series(seeds["test"], 32, 512)
    baseline, selected_alpha, selected_order = baseline_scores(train, validation, test)
    results = {}
    for depth in args.depths:
        model, selected_update, train_features, val_features = train_readout(
            train, validation, args.seed + depth, args.updates, depth, windows, args.include_variation
        )
        metric, _, _ = score(model, test, depth, windows, args.include_variation)
        n_signature = len(windows) * sum(2**order for order in range(1, depth + 1))
        results[str(depth)] = dict(signature_depth=depth, windows=windows,
                                   selected_update=selected_update,
                                   parameters=sum(p.numel() for p in model.parameters()),
                                   readout_features=train_features.shape[-1],
                                   signature_feature_count=n_signature,
                                   realized_variation_features=args.include_variation,
                                   validation_feature_scale="mean/std fitted on training paths",
                                   mae=metric["mae"], rmse=metric["rmse"])
        if args.benchmark_sizes:
            parity_error = check_streaming_features(test[:1, :], depth, windows,
                                                    args.include_variation)
            timings = benchmark_streaming_updates(
                model, args.seed + 5000, depth, windows, args.include_variation,
                args.benchmark_sizes, args.benchmark_samples
            )
            results[str(depth)]["streaming_feature_parity_max_abs"] = parity_error
            results[str(depth)]["streaming_cpu_benchmark"] = {
                "device": "CPU",
                "runtime": {"python": platform.python_version(), "platform": platform.platform(),
                            "pytorch": torch.__version__, "numpy": np.__version__,
                            "torch_threads": torch.get_num_threads()},
                "samples_per_checkpoint": args.benchmark_samples,
                "includes": "signature update, periodic window refresh, and PyTorch readout",
                "excludes": "series generation, logging, callback work, and Python object overhead in numeric state bytes",
                "checkpoints": timings,
            }
            print(f"streaming depth={depth} parity={parity_error:.3g} "
                  f"state={timings[-1]['numeric_state_bytes']} B", flush=True)
        print(f"depth={depth} MAE={metric['mae']:.4f} RMSE={metric['rmse']:.4f}", flush=True)
    reference = json.loads(Path("results/signature_probe.json").read_text())
    output = dict(seed=args.seed, split_seeds=seeds, updates_per_model=args.updates,
                  windows=windows, realized_variation_features=args.include_variation,
                  selected_alpha=selected_alpha, selected_ar_order=selected_order,
                  recurrent_full_history=reference["quality"]["Recurrent_lens_full_sequence_training"],
                  global_signature_depth4=reference["quality"]["Signature_depth_4"],
                  baselines={"AR(32)": errors(test[:, WARMUP:], baseline["AR"][:, WARMUP-1:]),
                             "Persistence": errors(test[:, WARMUP:], baseline["Persistence_EWMA"][:, WARMUP-1:])},
                  multiscale_trailing_signatures=results,
                  note="Quality scoring uses batch feature generation; the optional CPU benchmark uses explicit bounded online state and times one signature update plus readout per event.")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, indent=2) + "\n")
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
