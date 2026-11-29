import unittest

from reflex import Event, Reflex


class PreviousValuePredictor:
    """Small deterministic predictor for checking the event/reaction contract."""

    def initial_state(self):
        return None

    def update(self, value, state):
        forecast = 0.0 if state is None else state
        return forecast, value


class ReflexTests(unittest.TestCase):
    def test_reaction_uses_previous_forecast_and_cooldown(self):
        reflex = Reflex(PreviousValuePredictor(), threshold=2.0,
                       warmup_events=0, cooldown_events=2)
        state = reflex.initial_state()
        reactions = []

        for index, value in enumerate([0.0, 0.0, 10.0, 0.0, 0.0, -6.0]):
            result = reflex.handle(Event(str(index), value), state)
            state = result.state
            if result.reaction is not None:
                reactions.append(result.reaction)

        self.assertEqual([reaction.event_index for reaction in reactions], [2, 5])
        self.assertEqual([reaction.residual for reaction in reactions], [10.0, -6.0])
        self.assertEqual(state.events_seen, 6)

    def test_warmup_and_strict_threshold(self):
        reflex = Reflex(PreviousValuePredictor(), threshold=10.0,
                       warmup_events=2, cooldown_events=0)
        state = reflex.initial_state()
        outputs = []
        for index, value in enumerate([0.0, 0.0, 10.0, 10.0]):
            result = reflex.handle(Event(f"e{index}", value), state)
            state = result.state
            outputs.append(result.reaction)

        self.assertEqual(outputs[:3], [None, None, None])
        self.assertIsNone(outputs[3])  # residual equals threshold; rule is strictly greater.

    def test_invalid_events_are_rejected_without_advancing_state(self):
        reflex = Reflex(PreviousValuePredictor(), threshold=1.0)
        state = reflex.initial_state()
        for event in (Event("", 0.0), Event("bad", float("nan"))):
            with self.assertRaises(ValueError):
                reflex.handle(event, state)
        self.assertEqual(state.events_seen, 0)


if __name__ == "__main__":
    unittest.main()
