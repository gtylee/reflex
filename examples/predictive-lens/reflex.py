"""A small, model-agnostic event -> reaction runtime for REFLEX."""

from dataclasses import dataclass
import math
from typing import Generic, Protocol, TypeVar

import torch

try:  # Supports both ``python experiment.py`` and package-style imports.
    from .lens import Lens, State as LensState
except ImportError:
    from lens import Lens, State as LensState


S = TypeVar("S")


@dataclass(frozen=True)
class Event:
    """One observation arriving from a stream."""

    event_id: str
    value: float
    timestamp: str | None = None


@dataclass(frozen=True)
class Reaction:
    """A reviewable decision emitted for an event."""

    kind: str
    event_id: str
    event_index: int
    reason: str
    observed: float
    expected: float
    residual: float
    threshold: float


class Predictor(Protocol[S]):
    """The only model contract needed by the event/reaction runtime."""

    def initial_state(self) -> S: ...

    def update(self, value: float, state: S) -> tuple[float, S]:
        """Consume this value and return a forecast for the next event."""


class LensPredictor:
    """Adapter for the prototype PyTorch lens in ``lens.py``."""

    def __init__(self, lens: Lens):
        self.lens = lens.eval() if callable(getattr(lens, "eval", None)) else lens

    def initial_state(self) -> LensState:
        return self.lens.initial_state()

    @torch.inference_mode()
    def update(self, value: float, state: LensState) -> tuple[float, LensState]:
        x = state.last.new_tensor([[value]])
        forecast, next_state = self.lens.step(x, state)
        return float(forecast.item()), next_state


@dataclass(frozen=True)
class ReflexState(Generic[S]):
    """Caller-owned recurrent and policy state for one stream."""

    predictor_state: S
    pending_forecast: float | None = None
    events_seen: int = 0
    next_eligible_index: int = 0


@dataclass(frozen=True)
class StepResult(Generic[S]):
    state: ReflexState[S]
    reaction: Reaction | None


class Reflex(Generic[S]):
    """Turn each event into updated state and, when warranted, a reaction.

    The arriving event is first compared with the forecast issued after the
    previous event. The predictor then consumes the event and prepares the
    forecast used for the next one. The threshold is supplied by the caller,
    typically from a separate calibration stream.
    """

    def __init__(
        self,
        predictor: Predictor[S],
        threshold: float,
        *,
        warmup_events: int = 48,
        cooldown_events: int = 4,
    ):
        if not math.isfinite(threshold) or threshold < 0:
            raise ValueError("threshold must be finite and nonnegative")
        if warmup_events < 0:
            raise ValueError("warmup_events must be nonnegative")
        if cooldown_events < 0:
            raise ValueError("cooldown_events must be nonnegative")
        self.predictor = predictor
        self.threshold = float(threshold)
        self.warmup_events = int(warmup_events)
        self.cooldown_events = int(cooldown_events)

    def initial_state(self) -> ReflexState[S]:
        return ReflexState(
            predictor_state=self.predictor.initial_state(),
            next_eligible_index=self.warmup_events,
        )

    def handle(self, event: Event, state: ReflexState[S]) -> StepResult[S]:
        """Consume one event; return the new state and an optional reaction."""
        if not event.event_id:
            raise ValueError("event_id must be nonempty")
        if not math.isfinite(event.value):
            raise ValueError("event value must be finite")

        index = state.events_seen
        reaction = None
        if (
            state.pending_forecast is not None
            and index >= self.warmup_events
            and index >= state.next_eligible_index
        ):
            residual = float(event.value - state.pending_forecast)
            if abs(residual) > self.threshold:
                reaction = Reaction(
                    kind="anomaly_detected",
                    event_id=event.event_id,
                    event_index=index,
                    reason="absolute forecast error exceeded the calibrated threshold",
                    observed=float(event.value),
                    expected=float(state.pending_forecast),
                    residual=residual,
                    threshold=self.threshold,
                )

        next_forecast, predictor_state = self.predictor.update(
            float(event.value), state.predictor_state
        )
        next_eligible = state.next_eligible_index
        if reaction is not None:
            next_eligible = index + self.cooldown_events + 1

        next_state = ReflexState(
            predictor_state=predictor_state,
            pending_forecast=next_forecast,
            events_seen=index + 1,
            next_eligible_index=next_eligible,
        )
        return StepResult(state=next_state, reaction=reaction)


__all__ = [
    "Event",
    "LensPredictor",
    "Predictor",
    "Reaction",
    "Reflex",
    "ReflexState",
    "StepResult",
]
