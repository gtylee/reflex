"""Measure actual batch-one online updates and restarts from an empty state."""
import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter, perf_counter_ns

import numpy as np
import torch

from data import series
from experiment import environment
from lens import Lens, resolve_device, sync


@torch.inference_mode()
def benchmark(model, device, sizes, samples, chunk_size, repeats, seed):
    # This array is the input fixture for repeatable replays. The lens owns none of it.
    values, _ = series(seed, 1, max(sizes) + samples)
    x = torch.from_numpy(values).to(device).unsqueeze(-1)
    warm = model.initial_state()
    for t in range(128):
        _, warm = model.step(x[:, t % x.size(1)], warm)
    model(x[:, :chunk_size])
    sync(device)

    state = model.initial_state()
    rows, processed, seconds = [], 0, 0.
    for n in sizes:
        start = perf_counter()
        for t in range(processed, n):
            forecast, state = model.step(x[:, t], state)
        sync(device)
        seconds += perf_counter() - start
        processed = n

        # Advance a private branch through actual subsequent observations.
        # Input indexing and transfer are excluded from single-event latency.
        durations = []
        branch = state
        for t in range(n, n + samples):
            event = x[:, t]
            sync(device)
            start_ns = perf_counter_ns()
            _, branch = model.step(event, branch)
            sync(device)
            durations.append((perf_counter_ns() - start_ns) / 1e3)

        # Full replay also predicts every timestamp, chunked to cap workspace.
        replays = []
        for _ in range(repeats):
            carry = model.initial_state()
            sync(device)
            start = perf_counter()
            for pos in range(0, n, chunk_size):
                predictions, carry = model(x[:, pos:min(pos + chunk_size, n)], carry)
            sync(device)
            replays.append(perf_counter() - start)
        endpoint = predictions[:, -1]
        torch.testing.assert_close(forecast, endpoint, atol=3e-5, rtol=3e-5)
        for a, b in zip(state, carry):
            torch.testing.assert_close(a, b, atol=3e-5, rtol=3e-5)
        # In particular the previous-observation tensor must not alias the input fixture.
        storage_bytes = sum(t.untyped_storage().nbytes() for t in state)
        assert storage_bytes == state.nbytes()
        row = dict(observations=n, stream_seconds_cumulative=seconds,
                   latency_us_p50=float(np.median(durations)), latency_us_p95=float(np.percentile(durations, 95)),
                   state_bytes=state.nbytes(), state_storage_bytes=storage_bytes,
                   replay_seconds_median=float(np.median(replays)), replay_seconds=replays,
                   endpoint_abs_error=float((forecast-endpoint).abs().max()),
                   state_max_abs_error=max(float((a-b).abs().max()) for a, b in zip(state, carry)),
                   update_us=durations)
        rows.append(row)
        print(f"{n:,} events | {row['latency_us_p50']:.1f} us | {storage_bytes} bytes | "
              f"replay {row['replay_seconds_median']:.4f} s", flush=True)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", choices=["cpu", "mps", "auto"], default="cpu")
    parser.add_argument("--checkpoint", type=Path, default=Path("results/lens.pt"))
    parser.add_argument("--out", type=Path, default=Path("results/benchmark.json"))
    parser.add_argument("--sizes", nargs="+", type=int, default=[1000, 10000, 100000, 1000000])
    parser.add_argument("--samples", type=int, default=256)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--chunk-size", type=int, default=256)
    parser.add_argument("--seed", type=int, default=2031)
    args = parser.parse_args()
    if min(*args.sizes, args.chunk_size, args.samples, args.repeats) < 1:
        parser.error("All sizes and repetition counts must be positive.")
    device = resolve_device(args.device)
    torch.set_num_threads(1)
    model = Lens().to(device).eval()
    model.load_state_dict(torch.load(args.checkpoint, weights_only=True, map_location=device))
    rows = benchmark(model, device, sorted(set(args.sizes)), args.samples, args.chunk_size, args.repeats, args.seed)
    result = dict(environment=environment(device), seed=args.seed, samples=args.samples, repeats=args.repeats,
                  chunk_size=args.chunk_size, checkpoint_sha256=hashlib.sha256(args.checkpoint.read_bytes()).hexdigest(),
                  rows=rows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
