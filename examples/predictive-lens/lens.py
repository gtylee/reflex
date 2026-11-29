"""A small univariate REFLEX lens. State belongs to the caller, one row per stream."""
from typing import NamedTuple

import torch
from torch import Tensor, nn


class State(NamedTuple):
    matrix: Tensor       # [batch, value, key]
    normalizer: Tensor   # [batch, key]
    last: Tensor         # [batch, 1], for the causal difference feature

    def nbytes(self):
        return sum(t.numel() * t.element_size() for t in self)


class Lens(nn.Module):
    def __init__(self, dimension=8, width=32):
        super().__init__()
        self.dimension = dimension
        self.encoder = nn.Sequential(nn.Linear(2, width), nn.Tanh())
        self.project = nn.Linear(width, 4 * dimension + 2)
        self.readout = nn.Sequential(nn.Linear(width + dimension, width), nn.Tanh(), nn.Linear(width, 1))

    def initial_state(self, batch=1):
        zeros = self.project.weight.new_zeros
        d = self.dimension
        return State(zeros(batch, d, d), zeros(batch, d), zeros(batch, 1))

    def _features(self, x, previous):
        hidden = self.encoder(torch.cat((x, x - previous), dim=-1))
        d = self.dimension
        q, k, v, out, forget, write = self.project(hidden).split([d, d, d, d, 1, 1], dim=-1)
        return hidden, q.tanh(), k.tanh(), v.tanh(), out.sigmoid(), (forget + 2).sigmoid(), write.sigmoid()

    def _predict(self, x, hidden, q, out, matrix, normalizer):
        retrieval = (matrix @ q.unsqueeze(-1)).squeeze(-1)
        divisor = (normalizer * q).sum(dim=-1, keepdim=True).abs().clamp_min(1)
        return x + self.readout(torch.cat((hidden, out * retrieval / divisor), dim=-1))

    def step(self, x: Tensor, state: State):
        """Consume [batch, 1] of observations. Return next forecast and new state."""
        hidden, q, k, v, out, f, i = self._features(x, state.last)
        weighted_key = i * k
        matrix = f.unsqueeze(-1) * state.matrix + v.unsqueeze(-1) * weighted_key.unsqueeze(-2)
        normalizer = f * state.normalizer + weighted_key
        forecast = self._predict(x, hidden, q, out, matrix, normalizer)
        return forecast, State(matrix, normalizer, x.clone())

    def forward(self, x: Tensor, state: State | None = None):
        """Replay [batch, time, 1] by parallel composition of affine updates within a chunk."""
        if x.ndim != 3 or x.shape[-1] != 1 or x.shape[1] == 0:
            raise ValueError("Expected [batch, nonempty time, 1].")
        state = self.initial_state(x.shape[0]) if state is None else state
        previous = torch.cat((state.last.unsqueeze(1), x[:, :-1]), dim=1)
        hidden, q, k, v, out, f, i = self._features(x, previous)
        weighted_key = i * k
        # A final row carries n beside C. Each transition is S -> f * S + b.
        outer = v.unsqueeze(-1) * weighted_key.unsqueeze(-2)
        bias = torch.cat((outer, weighted_key.unsqueeze(-2)), dim=-2)
        decay = f.unsqueeze(-1)
        stride = 1
        while stride < x.shape[1]:
            tail = bias[:, stride:] + decay[:, stride:] * bias[:, :-stride]
            bias = torch.cat((bias[:, :stride], tail), dim=1)
            decay = torch.cat((decay[:, :stride], decay[:, stride:] * decay[:, :-stride]), dim=1)
            stride *= 2
        incoming = torch.cat((state.matrix, state.normalizer.unsqueeze(-2)), dim=-2)
        memory = bias + decay * incoming.unsqueeze(1)
        matrix, normalizer = memory[..., :-1, :], memory[..., -1, :]
        forecast = self._predict(x, hidden, q, out, matrix, normalizer)
        # Materialize compact state. A view could keep a whole replay buffer alive.
        final = State(matrix[:, -1].clone(), normalizer[:, -1].clone(), x[:, -1].clone())
        return forecast, final


def resolve_device(name):
    if name == "cpu":
        return torch.device("cpu")
    if torch.backends.mps.is_available():
        return torch.device("mps")
    if name == "mps":
        raise RuntimeError("MPS is unavailable. Use --device cpu or --device auto.")
    return torch.device("cpu")


def sync(device):
    if device.type == "mps":
        torch.mps.synchronize()
