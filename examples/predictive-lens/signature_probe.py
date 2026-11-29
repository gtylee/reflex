"""Compare a path-signature feature lens with a learned recurrent lens.

The signature is computed on the two-channel path (normalized elapsed time, value).
Training and validation use the same full 512-event histories for both models.
"""
import argparse
import copy
import json
import time
from pathlib import Path

import numpy as np
import torch
from torch import nn

from data import series
from experiment import WARMUP, ar_fit, ar_forecast, errors, ewma
from lens import Lens


MAX_LENGTH = 512


def path_signature_features(values, depth):
    """Return [batch, time, feature] values for x, dx and signature levels 1..depth."""
    batch, length = values.shape
    previous = np.concatenate((np.zeros((batch, 1), dtype=values.dtype), values[:, :-1]), axis=1)
    dx = values - previous
    increments = np.stack((np.full_like(dx, 1.0 / MAX_LENGTH), dx), axis=-1).astype(np.float64)
    levels = [np.zeros((batch, 2**order), dtype=np.float64) for order in range(depth + 1)]
    levels[0][:, 0] = 1.0
    rows = np.empty((batch, length, 2 + sum(2**order for order in range(1, depth + 1))), dtype=np.float32)

    for t in range(length):
        increment = increments[:, t]
        segment = [np.ones((batch, 1), dtype=np.float64)]
        for order in range(1, depth + 1):
            segment.append(np.einsum("bi,bj->bij", segment[-1], increment).reshape(batch, -1) / order)

        updated = [levels[0]]
        for order in range(1, depth + 1):
            value = np.zeros_like(levels[order])
            for old_order in range(order + 1):
                new_order = order - old_order
                value += np.einsum("bi,bj->bij", levels[old_order], segment[new_order]).reshape(batch, -1)
            updated.append(value)
        levels = updated
        rows[:, t] = np.concatenate((values[:, t:t+1], dx[:, t:t+1], *levels[1:]), axis=-1)

    return rows


class SignatureReadout(nn.Module):
    def __init__(self, input_dim, mean, scale, width=32):
        super().__init__()
        self.register_buffer("mean", mean)
        self.register_buffer("scale", scale)
        self.network = nn.Sequential(nn.Linear(input_dim, width), nn.Tanh(),
                                     nn.Linear(width, width), nn.Tanh(), nn.Linear(width, 1))

    def forward(self, features):
        current = features[..., :1]
        normalized = (features - self.mean) / self.scale
        return current + self.network(normalized)


class SignatureState:
    """Streaming truncated signature plus last value for a batch of paths."""
    def __init__(self, levels, last):
        self.levels = levels
        self.last = last

    def nbytes(self):
        return sum(t.numel() * t.element_size() for t in self.levels) + self.last.numel() * self.last.element_size()


class SignatureLens(nn.Module):
    def __init__(self, depth, mean, scale, width=32):
        super().__init__()
        self.depth = depth
        input_dim = 2 + sum(2**order for order in range(1, depth + 1))
        self.readout = SignatureReadout(input_dim, mean, scale, width)

    def initial_state(self, batch, reference):
        levels = [reference.new_zeros((batch, 2**order)) for order in range(1, self.depth + 1)]
        return SignatureState(levels, reference.new_zeros((batch, 1)))

    def step(self, x, state):
        delta_x = x - state.last
        increment = torch.cat((torch.full_like(x, 1.0 / MAX_LENGTH), delta_x), dim=-1)
        segment = [torch.ones_like(x)]
        for order in range(1, self.depth + 1):
            segment.append(torch.einsum("bi,bj->bij", segment[-1], increment).flatten(1) / order)

        updated = []
        for order in range(1, self.depth + 1):
            level = torch.zeros_like(state.levels[order - 1])
            for old_order in range(order + 1):
                new_order = order - old_order
                old_level = x.new_ones((x.shape[0], 1)) if old_order == 0 else state.levels[old_order - 1]
                term = torch.einsum("bi,bj->bij", old_level, segment[new_order]).flatten(1)
                level = level + term
            updated.append(level)

        features = torch.cat((x, delta_x, *updated), dim=-1)
        forecast = self.readout(features)
        return forecast, SignatureState(updated, x.clone())

    def forward(self, features):
        """Predict from already-computed [batch, time, feature] signatures."""
        return self.readout(features)


def standardized_signature(train_features):
    mean = train_features.mean(axis=(0, 1), keepdims=True)
    scale = train_features.std(axis=(0, 1), keepdims=True)
    scale = np.maximum(scale, 1e-5)
    return torch.from_numpy(mean.reshape(-1)), torch.from_numpy(scale.reshape(-1))


def fit_recurrent(train, validation, seed, updates, device):
    torch.manual_seed(seed)
    model = Lens().to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.003)
    rng = np.random.default_rng(seed)
    train_tensor = torch.from_numpy(train).to(device).unsqueeze(-1)
    val_tensor = torch.from_numpy(validation).to(device).unsqueeze(-1)
    best_state, best_update, best_mae = None, None, float("inf")
    for update in range(1, updates + 1):
        rows = rng.integers(len(train), size=48)
        prediction, _ = model(train_tensor[rows, :-1])
        loss = torch.nn.functional.smooth_l1_loss(
            prediction[:, WARMUP - 1:].contiguous(), train_tensor[rows, WARMUP:].contiguous(), beta=.4
        )
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.)
        optimizer.step()
        if update % 50 == 0 or update == updates:
            validation_prediction, _ = model(val_tensor[:, :-1])
            mae = float((validation_prediction[:, WARMUP - 1:] - val_tensor[:, WARMUP:]).abs().mean().detach())
            if mae < best_mae:
                best_state, best_update, best_mae = copy.deepcopy(model.state_dict()), update, mae
    model.load_state_dict(best_state)
    return model.eval(), best_update


def fit_signature(train, validation, seed, updates, device, depth):
    features = path_signature_features(train, depth)
    val_features = path_signature_features(validation, depth)
    mean, scale = standardized_signature(features)
    model = SignatureLens(depth, mean, scale).to(device)
    torch.manual_seed(seed)
    # Resetting the seed after construction makes the head initialization explicit.
    for module in model.readout.network:
        if isinstance(module, nn.Linear):
            module.reset_parameters()
    optimizer = torch.optim.AdamW(model.parameters(), lr=.003)
    rng = np.random.default_rng(seed)
    train_features = torch.from_numpy(features).to(device)
    val_features_tensor = torch.from_numpy(val_features).to(device)
    train_targets = torch.from_numpy(train[:, 1:]).to(device).unsqueeze(-1)
    val_targets = torch.from_numpy(validation[:, 1:]).to(device).unsqueeze(-1)
    best_state, best_update, best_mae = None, None, float("inf")
    for update in range(1, updates + 1):
        rows = rng.integers(len(train), size=48)
        prediction = model(train_features[rows, :-1])
        loss = torch.nn.functional.smooth_l1_loss(
            prediction[:, WARMUP - 1:].contiguous(), train_targets[rows, WARMUP - 1:].contiguous(), beta=.4
        )
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.)
        optimizer.step()
        if update % 50 == 0 or update == updates:
            validation_prediction = model(val_features_tensor[:, :-1])
            mae = float((validation_prediction[:, WARMUP - 1:] - val_targets[:, WARMUP - 1:]).abs().mean().detach())
            if mae < best_mae:
                best_state, best_update, best_mae = copy.deepcopy(model.state_dict()), update, mae
    model.load_state_dict(best_state)
    return model.eval(), best_update, features, val_features, mean, scale


@torch.inference_mode()
def evaluate_recurrent(model, values, device):
    x = torch.from_numpy(values[:, :-1]).to(device).unsqueeze(-1)
    prediction, _ = model(x)
    return prediction.squeeze(-1).cpu().numpy()


@torch.inference_mode()
def evaluate_signature(model, features, device):
    x = torch.from_numpy(features[:, :-1]).to(device)
    return model(x).squeeze(-1).cpu().numpy()


@torch.inference_mode()
def signature_streaming_check(model, raw, device, depth):
    x = torch.from_numpy(raw).to(device).reshape(1, -1, 1)
    state = model.initial_state(1, x)
    online = []
    for t in range(x.shape[1]):
        forecast, state = model.step(x[:, t], state)
        online.append(forecast)
    online = torch.cat(online, dim=1).squeeze(-1).cpu().numpy()
    return online, state


def baseline_scores(train, validation, test):
    def val_mae(pred):
        return errors(validation[:, WARMUP:], pred[:, WARMUP - 1:])["mae"]

    alpha = min([.05, .15, .3, .5, .7, .85, 1.], key=lambda a: val_mae(ewma(validation[:, :-1], a)))
    coefficients = [ar_fit(train, order) for order in [1, 2, 4, 8, 16, 32]]
    ar = min(coefficients, key=lambda coef: val_mae(ar_forecast(validation[:, :-1], coef)))
    return {"Persistence_EWMA": ewma(test[:, :-1], alpha), "AR": ar_forecast(test[:, :-1], ar)}, alpha, len(ar) - 1


def score_set(predictions, truth):
    scored = {}
    target = truth[:, WARMUP:]
    for name, pred in predictions.items():
        estimate = pred[:, WARMUP - 1:]
        scored[name] = errors(target, estimate)
    return scored


@torch.inference_mode()
def benchmark_signature_step(model, seed, samples=256):
    values, _ = series(seed, 1, 10000 + samples)
    x = torch.from_numpy(values).unsqueeze(-1)
    state = model.initial_state(1, x)
    rows = []
    consumed = 0
    for end in [1000, 10000]:
        for t in range(consumed, end):
            _, state = model.step(x[:, t], state)
        consumed = end
        branch = state
        durations = []
        for t in range(end, end + samples):
            start = time.perf_counter_ns()
            _, branch = model.step(x[:, t], branch)
            durations.append((time.perf_counter_ns() - start) / 1e3)
        rows.append({"observations": end, "state_bytes": state.nbytes(),
                     "step_p50_us": float(np.median(durations)),
                     "step_p95_us": float(np.percentile(durations, 95))})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--updates", type=int, default=400)
    parser.add_argument("--depths", nargs="+", type=int, default=[2, 3, 4])
    parser.add_argument("--out", type=Path, default=Path("results/signature_probe.json"))
    args = parser.parse_args()
    if args.updates < 50 or args.updates % 50:
        parser.error("--updates must be a positive multiple of 50")
    if any(depth not in [2, 3, 4] for depth in args.depths):
        parser.error("Supported signature depths are 2, 3 and 4")
    torch.set_num_threads(1)
    device = torch.device("cpu")
    seeds = {name: args.seed + offset for offset, name in enumerate(["train", "validation", "test"])}
    train, _ = series(seeds["train"], 80, 512)
    validation, _ = series(seeds["validation"], 16, 512)
    test, _ = series(seeds["test"], 32, 512)
    _, alpha, ar_order = baseline_scores(train, validation, test)
    predictions = {}
    metadata = {}
    signature_models = {}

    recurrent, best_update = fit_recurrent(train, validation, args.seed, args.updates, device)
    predictions["Recurrent_lens_full_sequence_training"] = evaluate_recurrent(recurrent, test, device)
    metadata["recurrent_lens"] = {"parameters": sum(p.numel() for p in recurrent.parameters()),
                                  "best_update": best_update, "state_floats": 73, "state_bytes": 292}
    print(f"recurrent lens trained, selected update {best_update}", flush=True)

    for depth in args.depths:
        signature_model, best_update, train_features, val_features, mean, scale = fit_signature(
            train, validation, args.seed + depth, args.updates, device, depth
        )
        signature_models[depth] = signature_model
        test_features = path_signature_features(test, depth)
        name = f"Signature_depth_{depth}"
        predictions[name] = evaluate_signature(signature_model, test_features, device)
        nontrivial = sum(2**order for order in range(1, depth + 1))
        metadata[name] = {"parameters": sum(p.numel() for p in signature_model.parameters()),
                          "best_update": best_update, "channels": ["elapsed_time", "value"],
                          "signature_depth": depth, "signature_features": nontrivial,
                          "stream_state_floats_including_last_value": nontrivial + 1,
                          "stream_state_bytes_fp32": (nontrivial + 1) * 4}
        print(f"signature depth {depth} trained, selected update {best_update}", flush=True)

    baseline, _, _ = baseline_scores(train, validation, test)
    predictions.update(baseline)
    quality = score_set(predictions, test)

    # Check the stateful implementation against the full-path batch feature calculation.
    depth = max(args.depths)
    model = signature_models[depth]
    features = path_signature_features(test[:1], depth)
    online, state = signature_streaming_check(model, test[0], device, depth)
    batch = evaluate_signature(model, features, device)
    parity_error = float(np.max(np.abs(online[:, :-1] - batch)))
    results = dict(seed=args.seed, split_seeds=seeds, updates_per_model=args.updates,
                   training_protocol="same full 512-event trajectories for each neural architecture",
                   signature_definition="piecewise-linear path signature of (event_index / 512, observed_value)",
                   alpha_selected_by_validation=alpha, ar_order_selected_by_validation=ar_order,
                   models=metadata, quality=quality,
                   signature_streaming_check={"depth": depth, "state_bytes": state.nbytes(),
                                              "max_batch_vs_step_forecast_abs_diff": parity_error},
                   signature_update_benchmark={})
    results["signature_update_benchmark"] = benchmark_signature_step(model, 2040)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
