"""Seeded synthetic series. Regime IDs are evaluation metadata only."""
import numpy as np


def series(seed, count, length):
    rng = np.random.default_rng(seed)
    values = np.empty((count, length), dtype=np.float32)
    labels = np.empty((count, length), dtype=np.int8)
    # Each segment redraws level, amplitude and period. Preserve phase across switches.
    periods = (45., 15., 6.8)
    for row in range(count):
        idx = 0
        regime = int(rng.integers(3))
        phase = rng.uniform(0, 2 * np.pi)
        while idx < length:
            end = min(length, idx + int(rng.integers(35, 115)))
            n = end - idx
            rate = 2 * np.pi / (periods[regime] * rng.uniform(.9, 1.1))
            level = rng.uniform(-1.4, 1.4)
            amplitude = rng.uniform(.7, 1.6)
            angles = phase + rate * np.arange(n)
            noise = rng.normal(0., (.08, .12, .16)[regime], n)
            values[row, idx:end] = level + amplitude * np.sin(angles) + noise
            labels[row, idx:end] = regime
            phase = (phase + rate * n) % (2 * np.pi)
            regime = (regime + int(rng.integers(1, 3))) % 3
            idx = end
    return values, labels
