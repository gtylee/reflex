"""Train, compare, calibrate and demonstrate one-step-ahead forecasting."""
import argparse
import copy
import json
import platform
import subprocess
from pathlib import Path

import numpy as np
import torch

from data import series
from lens import Lens, State, resolve_device
from reflex import Event, LensPredictor, Reflex

WARMUP = 48  # first scored target is at this zero-based index


def environment(device):
    cpu = platform.processor()
    if platform.system() == "Darwin":
        cpu = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip()
    return dict(cpu=cpu, system=platform.platform(), python=platform.python_version(), torch=str(torch.__version__),
                numpy=np.__version__, device=str(device), threads=torch.get_num_threads(),
                mps_available=torch.backends.mps.is_available())


def errors(y, pred):
    e = np.asarray(y, dtype=np.float64) - pred
    return dict(mae=float(np.abs(e).mean()), rmse=float(np.sqrt((e ** 2).mean())))


@torch.inference_mode()
def replay(model, x, device, chunk=128):
    data = torch.from_numpy(x).to(device).unsqueeze(-1)
    preds, state = [], None
    for part in data.split(chunk, dim=1):
        p, state = model(part, state)
        preds.append(p.squeeze(-1).cpu().numpy())
    return np.concatenate(preds, axis=1)


def fit(train, val, seed, device, updates):
    model = Lens().to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=.003)
    rng = np.random.default_rng(seed)
    best, best_update, best_mae = None, None, float("inf")
    trace = []
    for update in range(1, updates + 1):
        rows = rng.integers(len(train), size=48)
        starts = rng.integers(train.shape[1] - 64, size=48)
        windows = train[rows[:, None], starts[:, None] + np.arange(65)]
        batch = torch.from_numpy(windows).to(device).unsqueeze(-1)
        p, _ = model(batch[:, :-1])
        loss = torch.nn.functional.smooth_l1_loss(p[:, 12:].contiguous(), batch[:, 13:].contiguous(), beta=.4)
        opt.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.)
        opt.step()
        if update % 50 == 0 or update == updates:
            val_p = replay(model, val[:, :-1], device)
            mae = errors(val[:, WARMUP:], val_p[:, WARMUP - 1:])["mae"]
            trace.append(dict(update=update, validation_mae=mae))
            if mae < best_mae:
                best, best_update, best_mae = copy.deepcopy(model.state_dict()), update, mae
    model.load_state_dict(best)
    return model.eval(), best_update, trace


def ewma(x, alpha):
    pred = np.empty_like(x)
    pred[:, 0] = x[:, 0]
    for t in range(1, x.shape[1]):
        pred[:, t] = alpha * x[:, t] + (1 - alpha) * pred[:, t - 1]
    return pred


def lag_windows(x, p):
    return np.lib.stride_tricks.sliding_window_view(x, p, axis=1)


def ar_fit(x, p):
    a = lag_windows(x[:, :-1], p).reshape(-1, p).astype(np.float64)
    a = np.column_stack((a, np.ones(len(a))))
    return np.linalg.lstsq(a, x[:, p:].reshape(-1), rcond=None)[0]


def ar_forecast(x, coef):
    p = len(coef) - 1
    pred = np.full(x.shape, np.nan, dtype=np.float64)
    pred[:, p-1:] = lag_windows(x, p) @ coef[:-1] + coef[-1]
    return pred


def evaluate(model, train, val, test, labels, device):
    # Every method predicts x[t+1] from observations through t, on identical targets.
    def mae(pred):
        return errors(val[:, WARMUP:], pred[:, WARMUP-1:])["mae"]

    alphas = [.05, .15, .3, .5, .7, .85, 1.]
    alpha = min(alphas, key=lambda a: mae(ewma(val[:, :-1], a)))
    coefs = [ar_fit(train, p) for p in [1, 2, 4, 8, 16, 32]]
    coef = min(coefs, key=lambda c: mae(ar_forecast(val[:, :-1], c)))
    predictors = {"REFLEX": replay(model, test[:, :-1], device),
                  "EWMA": ewma(test[:, :-1], alpha), "AR": ar_forecast(test[:, :-1], coef)}
    truth = test[:, WARMUP:]
    target_labels = labels[:, WARMUP:]
    metrics = {}
    for name, pred in predictors.items():
        p = pred[:, WARMUP - 1:]
        by_regime = {regime: errors(truth[target_labels == j], p[target_labels == j])
                     for j, regime in enumerate(["slow", "medium", "fast"])}
        metrics[name] = dict(**errors(truth, p), by_regime=by_regime)
    # Pair whole independent paths. Resampling timestamps would ignore serial dependence.
    ar_err = np.abs(truth - predictors["AR"][:, WARMUP-1:])
    lens_err = np.abs(truth - predictors["REFLEX"][:, WARMUP-1:])
    difference_by_path = (ar_err - lens_err).mean(axis=1)
    boot = np.random.default_rng(1337).choice(difference_by_path, size=(5000, len(test)), replace=True).mean(axis=1)
    gain = dict(mean=float(difference_by_path.mean()), bootstrap_95=np.quantile(boot, [.025, .975]).tolist(),
                paths_favoring_lens=int((difference_by_path > 0).sum()), paths=len(test))
    # Matched diagnostic: retain x and dx; clear only C and n before every observation.
    # This ablates the trained weights at inference time.
    with torch.inference_mode():
        current = torch.from_numpy(test[:, :-1]).to(device)
        previous = torch.nn.functional.pad(current[:, :-1], (1, 0))
        empty = model.initial_state(current.numel())
        state = State(empty.matrix, empty.normalizer, previous.reshape(-1, 1))
        reset, _ = model.step(current.reshape(-1, 1), state)
        reset_pred = reset.reshape_as(current).cpu().numpy()[:, WARMUP-1:]
    return dict(scored_targets=truth.size, ewma_alpha=alpha, ar_order=len(coef)-1,
                ar_coefficients=coef.tolist(), models=metrics, ar_minus_reflex_mae=gain,
                memory_reset_each_event=errors(truth, reset_pred))


@torch.inference_mode()
def parity(model, stream, device):
    x = torch.from_numpy(stream).to(device).reshape(1, -1, 1)
    # A full, independent replay from zero at each selected prefix.
    checkpoints = {1, 7, 31, 63, 127, x.size(1)}
    state = model.initial_state()
    forecasts = []
    reports = []
    for t in range(x.size(1)):
        p, state = model.step(x[:, t], state)
        forecasts.append(p)
        if t + 1 in checkpoints:
            reference, s = model(x[:, :t+1])
            online = torch.stack(forecasts, dim=1)
            diff = float((online - reference).abs().max())
            state_diff = max(float((a-b).abs().max()) for a, b in zip(state, s))
            torch.testing.assert_close(online, reference, atol=3e-5, rtol=3e-5)
            for a, b in zip(state, s):
                torch.testing.assert_close(a, b, atol=3e-5, rtol=3e-5)
            reports.append(dict(prefix=t+1, max_forecast_abs_diff=diff, max_state_abs_diff=state_diff))
    return reports


class Watcher:
    """Compatibility helper that forwards emitted reactions to a callback."""
    def __init__(self, model, threshold, on_alert, cooldown=4):
        self.on_alert = on_alert
        self.reflex = Reflex(LensPredictor(model), threshold, warmup_events=WARMUP,
                             cooldown_events=cooldown)
        self.state = self.reflex.initial_state()

    def observe(self, t, value):
        if t != self.state.events_seen:
            raise ValueError(f"expected stream index {self.state.events_seen}, got {t}")
        result = self.reflex.handle(Event(event_id=str(t), value=float(value)), self.state)
        self.state = result.state
        if result.reaction is not None:
            event = result.reaction
            self.on_alert(dict(action="request_investigation", index=event.event_index,
                               observed=event.observed, prior_forecast=event.expected,
                               residual=event.residual, threshold=event.threshold))


def anomaly_demo(model, calibration, stream, device):
    cal = replay(model, calibration[:, :-1], device)
    residuals = np.abs(calibration[:, WARMUP:] - cal[:, WARMUP-1:])
    threshold = float(np.quantile(residuals, .995))
    modified = stream.copy()
    injections = {128: 5., 273: -5.5, 410: 6.}
    for t, amplitude in injections.items():
        modified[t] += amplitude
    events = []
    watcher = Watcher(model, threshold, events.append)
    for t, value in enumerate(modified):
        watcher.observe(t, float(value))
    fired = {event["index"] for event in events}
    tp = len(fired & injections.keys())
    return dict(threshold=threshold, calibration_quantile=.995, cooldown=4, eligible_indices=[WARMUP, len(stream)-1],
                injections=injections, true_positive=tp, false_positive=len(fired)-tp,
                missed=len(injections)-tp, events=events)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--device", choices=["auto", "cpu", "mps"], default="cpu")
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--updates", type=int, default=400)
    ap.add_argument("--out", type=Path, default=Path("results"))
    args = ap.parse_args()
    if args.updates < 1:
        ap.error("--updates must be positive")
    torch.set_num_threads(1)
    torch.manual_seed(args.seed)
    device = resolve_device(args.device)
    splits = {name: args.seed + offset for offset, name in enumerate(["train", "validation", "test", "calibration", "demo"])}
    train, _ = series(splits["train"], 80, 512)
    val, _ = series(splits["validation"], 16, 512)
    test, regimes = series(splits["test"], 32, 512)
    calibration, _ = series(splits["calibration"], 24, 512)
    demo, _ = series(splits["demo"], 1, 512)
    model, update, trace = fit(train, val, args.seed, device, args.updates)
    args.out.mkdir(parents=True, exist_ok=True)
    torch.save({k: v.cpu() for k, v in model.state_dict().items()}, args.out / "lens.pt")
    result = dict(environment=environment(device), seed=args.seed, split_seeds=splits, selected_update=update,
                  updates=args.updates, validation_curve=trace, parameters=sum(p.numel() for p in model.parameters()),
                  state_bytes=model.initial_state().nbytes(), warmup=WARMUP,
                  quality=evaluate(model, train, val, test, regimes, device),
                  parity=parity(model, test[0], device), anomaly=anomaly_demo(model, calibration, demo[0], device))
    (args.out / "experiment.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: result[k] for k in ["selected_update", "quality", "parity", "anomaly"]}, indent=2))


if __name__ == "__main__":
    main()
