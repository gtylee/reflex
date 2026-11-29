import io
import unittest
from unittest.mock import patch

import numpy as np
import torch

from data import series
from experiment import WARMUP, Watcher, ar_forecast, ewma, fit, parity
from lens import Lens, State, resolve_device


class LensTests(unittest.TestCase):
    def setUp(self):
        torch.set_num_threads(1)
        torch.manual_seed(51)
        self.model = Lens().eval()

    @torch.inference_mode()
    def test_prefix_replay(self):
        path = series(19, 1, 177)[0][0]
        self.assertEqual(len(parity(self.model, path, torch.device("cpu"))), 6)

    @torch.inference_mode()
    def test_serialized_state_and_weights_resume_independent_streams(self):
        x = torch.randn(3, 123, 1)
        whole, reference = self.model(x)
        _, prefix = self.model(x[:, :57])
        memory_file = io.BytesIO()
        torch.save((self.model.state_dict(), tuple(prefix)), memory_file)
        memory_file.seek(0)
        weights, carry = torch.load(memory_file, weights_only=True)
        restarted = Lens().eval()
        restarted.load_state_dict(weights)
        after, state = restarted(x[:, 57:], State(*carry))
        torch.testing.assert_close(after, whole[:, 57:])
        for a, b in zip(state, reference):
            torch.testing.assert_close(a, b)
        for k in range(3):
            single, _ = restarted(x[k:k+1])
            torch.testing.assert_close(single[0], whole[k])

    @torch.inference_mode()
    def test_prefix_is_causal_and_state_compact(self):
        x = torch.randn(2, 97, 1)
        prefix, s = self.model(x[:, :53])
        altered = x.clone()
        altered[:, 53:] += 100
        later, _ = self.model(altered)
        torch.testing.assert_close(prefix, later[:, :53])
        self.assertEqual(s.nbytes(), 2 * (8*8 + 8 + 1) * 4)
        self.assertEqual(s.nbytes(), sum(a.untyped_storage().nbytes() for a in s))
        before = tuple(a.clone() for a in s)
        self.model.step(x[:, 53], s)
        for a, b in zip(s, before):
            torch.testing.assert_close(a, b)

    def test_baselines_forecast_after_last_input(self):
        x = np.array([[2., 4., 8., 16.]])
        np.testing.assert_allclose(ewma(x, .5), [[2., 3., 5.5, 10.75]])
        # p=2. Most recent observation has coefficient 2.
        p = ar_forecast(x, np.array([0., 2., 0.]))
        np.testing.assert_allclose(p, [[np.nan, 8., 16., 32.]])

    def test_policy_uses_prior_and_respects_cooldown(self):
        class Echo:
            def initial_state(self):
                return self_model.initial_state()

            def step(self, x, state):
                return x, state

        self_model = self.model
        events = []
        watcher = Watcher(Echo(), 1., events.append, cooldown=2)
        for t, value in enumerate([0.] * WARMUP + [10., 0., 0., -6.]):
            watcher.observe(t, value)
        self.assertEqual([e["index"] for e in events], [WARMUP, WARMUP+3])
        self.assertEqual([e["residual"] for e in events], [10., -6.])

    def test_auto_falls_back_to_cpu(self):
        with patch("torch.backends.mps.is_available", return_value=False):
            self.assertEqual(resolve_device("auto").type, "cpu")
            with self.assertRaises(RuntimeError):
                resolve_device("mps")

    @unittest.skipUnless(torch.backends.mps.is_available(), "Apple MPS unavailable")
    def test_mps_training_entry_point(self):
        train, _ = series(10, 3, 100)
        val, _ = series(11, 2, 100)
        _, update, scores = fit(train, val, 12, torch.device("mps"), 1)
        self.assertEqual(update, 1)
        self.assertTrue(np.isfinite(scores[0]["validation_mae"]))

    @unittest.skipUnless(torch.backends.mps.is_available(), "Apple MPS unavailable")
    def test_mps_gradients_and_streaming(self):
        device = torch.device("mps")
        mps_model = Lens().to(device)
        mps_model.load_state_dict(self.model.state_dict())
        x = torch.randn(4, 33, 1)
        a, _ = self.model(x)
        b, _ = mps_model(x.to(device))
        torch.testing.assert_close(a, b.cpu(), rtol=3e-5, atol=3e-5)
        a.square().mean().backward()
        b.square().mean().backward()
        for cpu, mps in zip(self.model.parameters(), mps_model.parameters()):
            torch.testing.assert_close(cpu.grad, mps.grad.cpu(), rtol=2e-4, atol=2e-5)
        parity(mps_model, x[0, :, 0].numpy(), device)


if __name__ == "__main__":
    unittest.main()
