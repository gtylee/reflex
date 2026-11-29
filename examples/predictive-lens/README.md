# A stateful predictive lens for REFLEX

A single observation advances an explicitly owned state and produces a forecast for the next observation. On an Apple M2 Ultra, the trained lens retained **292 bytes per stream** and took **44.5–47.0 µs per CPU update** across histories of 1,000 to 1,000,000 observations. The example runs locally with PyTorch and NumPy. The separate [TiRex investigation](TIREX.md) uses the original pretrained checkpoints.

## Run the example

From this directory, using Python 3.11 on Apple silicon or a CPU machine with a supported PyTorch wheel, run these commands. The included checkpoint and results are ready to use. New runs below go into `rerun/`.

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
python experiment.py --device cpu --out rerun
python benchmark.py --device cpu --checkpoint rerun/lens.pt --out rerun/benchmark.json
```

The default CPU settings reproduce the reported run. `--device auto` selects Apple Metal Performance Shaders (MPS) when available and falls back to CPU otherwise. To train explicitly on MPS or repeat the shorter MPS benchmark with the supplied CPU-trained weights, use the following commands.

```sh
python experiment.py --device mps --out rerun/mps
python benchmark.py --device mps --sizes 1000 10000 --out rerun/benchmark_mps.json
```

## The framework: event → reaction

```python
import torch

from reflex import Event, LensPredictor, Reflex
from lens import Lens

lens = Lens().eval()
lens.load_state_dict(torch.load("results/lens.pt", map_location="cpu", weights_only=True))
reflex = Reflex(
    LensPredictor(lens),
    threshold=1.2494,       # example threshold, calibrated on separate data
    warmup_events=48,
    cooldown_events=4,
)
state = reflex.initial_state()  # one state per stream

for index, observation in enumerate([0.25, 0.32, 0.46]):
    result = reflex.handle(Event(event_id=str(index), value=observation), state)
    state = result.state
    if result.reaction is not None:
        print(result.reaction)
```

The public idea is: **an event comes in; REFLEX updates its state; a reaction comes out, or nothing happens.** A reaction names the event and includes the observed value, the forecast made before that event, the signed error and the threshold that was crossed. The caller decides what to do with it. The code above uses a sample threshold from the included demonstration; a real stream needs a threshold calibrated for its own data and alert rate.

`Reflex` only needs a predictor with `initial_state()` and `update(value, state) -> (forecast, state)`. `LensPredictor` adapts the included PyTorch model; a different predictor can implement that small contract. The full caller-owned `state` includes the predictor's matrix memory, previous forecast, event count and next eligible reaction index. Save those fields alongside the model version to resume the same stream. The tests check the prior-forecast timing, warm-up, threshold boundary and cooldown.

For this lens, a resumable snapshot can be stored as ordinary tensors and scalars:

```python
from lens import State
from reflex import ReflexState

torch.save({
    "predictor_state": tuple(state.predictor_state),
    "pending_forecast": state.pending_forecast,
    "events_seen": state.events_seen,
    "next_eligible_index": state.next_eligible_index,
}, "stream.pt")

saved = torch.load("stream.pt", map_location="cpu", weights_only=True)
state = ReflexState(
    predictor_state=State(*saved["predictor_state"]),
    pending_forecast=saved["pending_forecast"],
    events_seen=saved["events_seen"],
    next_eligible_index=saved["next_eligible_index"],
)
```

The model forecast is generated after consuming the current event, so it is used only to assess the *next* event. That ordering prevents the current observation from influencing its own anomaly score.

For direct forecasting without the reaction policy, `Lens.step(x, state)` still returns `(next_forecast, next_state)` as described below.

## What the lens learns

The encoder reads the current level and first difference. It produces bounded query, key and value vectors and sigmoid write, forget and output gates. For a single stream the update is

```text
C = f * C_previous + i * outer(v, k)
n = f * n_previous + i * k
retrieval = o * (C @ q) / max(1, abs(dot(n, q)))
forecast = x + readout(encoder_features, retrieval)
```

The **2,563-parameter** network borrows mLSTM's outer-product memory and query readout. Its bounded gates replace the exponential write gate and log-domain stabilization used in mLSTM. It uses one memory head and a small regression readout trained from scratch. A faithful xLSTM block stack and TiRex's pretrained patch tokenizer, weights and quantile head are outside this prototype. [Original xLSTM paper](https://arxiv.org/abs/2405.04517)

The event path updates the matrix directly. The training and replay path independently composes affine transitions in a parallel prefix scan. Six restarts from zero, through prefixes of 1 to 512 observations, compared every forecast so far and the three final state tensors. The largest CPU absolute discrepancy across forecasts was **2.38 × 10⁻⁷**. At one million observations the final stream/replay forecast difference was **2.38 × 10⁻⁷**. Replay and streaming group floating-point operations differently.

## Forecast quality

The generator switches among slow, medium and fast noisy oscillations at irregular intervals of 35–114 observations. Level, amplitude and period vary by segment. Regime IDs are available for scoring only. Training, validation, testing, calibration and the reaction demonstration use disjoint random seeds. All series have length 512. The training set contains 80 paths, validation 16, test 32 and calibration 24.

Training uses 400 AdamW updates with batches of 48 random 65-point windows, smooth L1 loss and a 12-prediction warm-up per window. Validation MAE chooses the checkpoint every 50 updates. A separate validation comparison chooses the EWMA coefficient and the order of a pooled least-squares AR with intercept. EWMA selects α = 1, so its forecast is simply the latest observed value. It serves as a persistence reference for these oscillating streams. It does not represent a structural forecasting competitor because it has no periodic or regime model. AR(32) is the more informative baseline here. It uses 32 lagged observations and a fitted intercept, so it can represent linear lag structure. All three methods forecast the same 14,848 held-out targets in original units, observing each true value before forecasting the next. The first scored target is index 48.

| One-step forecast | MAE | RMSE | Slow MAE | Medium MAE | Fast MAE |
|---|---:|---:|---:|---:|---:|
| REFLEX, update 400 | 0.2272 | 0.3189 | 0.1509 | 0.2411 | 0.2905 |
| AR(32) | 0.2352 | 0.3253 | 0.1776 | 0.2289 | 0.2985 |
| Persistence (EWMA with α = 1) | 0.3892 | 0.5355 | 0.1442 | 0.3361 | 0.6835 |

The useful accuracy comparison is REFLEX against AR(32), which can represent linear lag patterns. REFLEX reduced MAE by 3.4% and beat AR on 25 of 32 test paths. The paired mean MAE reduction was 0.00791, with a 95% bootstrap interval of 0.00431–0.01142 from 5,000 resamples of whole test paths. This interval describes test-path variation for one trained model and one generator. Clearing only the matrix and normalizer before every event raised the same trained model's MAE to 0.3291, indicating that persistent memory contributes on this task. The persistence result is a simple reference and should not be read as evidence of a 41.6% gain over a structure-aware model.


## Can a path signature replace the learned memory?

I tested a path signature as an explicit feature vector. A signature records iterated integrals of a path. For discrete observations, I represented each path with two channels, elapsed time and value. The code incrementally composes the truncated signature of each straight-line segment using Chen's identity. A two-hidden-layer MLP reads the current value, its first difference and the signature accumulated from the start of the stream. This gives a fixed-size, deterministic memory feature. [Signature definition and dimensions](https://openreview.net/pdf/747838be471ad2be1e600191335e76e92e333d94.pdf)

For a two-channel path, depth 2 has 6 nonconstant features, depth 3 has 14 and depth 4 has 30. The signature state also holds the previous value needed to form the next segment. At depth 4, that is 31 float32 values or 124 bytes per stream. The trained readout has 2,145 parameters. The recurrent lens holds 73 float32 state values or 292 bytes and has 2,563 parameters.

| Model, same 512-step train and validation paths | Selected update | State | Test MAE | Test RMSE |
|---|---:|---:|---:|---:|
| Recurrent lens | 350 | 292 B | **0.2242** | **0.3148** |
| Signature, depth 2 | 150 | 28 B | 0.3043 | 0.4215 |
| Signature, depth 3 | 150 | 60 B | 0.3058 | 0.4193 |
| Signature, depth 4 | 250 | 124 B | 0.2992 | 0.4143 |
| AR(32) | — | 32 past values | 0.2352 | 0.3253 |
| Persistence | — | 1 past value | 0.3892 | 0.5355 |

Each neural model received 400 training updates. Validation selected the checkpoint every 50 updates. The signature input features were standardized using training data. The recurrent comparator was retrained with the same full-history training protocol, so its MAE here (0.2242) differs slightly from the random-window training result above (0.2272).

The signature features **do flatten the memory into a fixed vector**, with less state than the recurrent lens at depth 4. On these switching oscillations, the depth-4 signature model had 0.2992 MAE, above AR(32) at 0.2352 and the recurrent lens at 0.2242. A likely explanation is that one global signature mixes early and recent regimes together. That interpretation follows from this generator and input design, and needs testing with local windows or other signature augmentations. Signature coordinates can also grow as stream duration increases, even though their number stays fixed. This run used a time coordinate normalized to a 512-observation path.

The reference depth-4 streaming implementation matched its full-sequence feature calculation within **1.17 × 10⁻⁶**. At 1,000 and 10,000 observations, the measured CPU update p50 was 126.0 and 123.8 µs with 124 B of signature state. These timings come from a small eager PyTorch implementation and are not a lower bound for optimized signature updates.

Run the experiment with `python signature_probe.py`. It writes the full scores, model sizes and timing samples to [signature results](results/signature_probe.json). [Signature feature and online-update implementation](signature_probe.py)

### Improving signature forecasting

I changed the readout from one signature over the whole stream to seven trailing signatures with windows of 8, 16, 32, 64, 128, 256 and 512 observations. Each window has its own normalized time/value path and starting value. The readout also receives the current level and difference. Adding one realized squared-variation feature per window gave a further, smaller gain. This variation is a plain extra feature, not another signature coordinate.

| Model, same 512-step split | Parameters | Test MAE | Test RMSE |
|---|---:|---:|---:|
| One global signature, depth 4 | 2,145 | 0.2992 | 0.4143 |
| Seven local signatures, depth 3 | 4,545 | 0.1902 | 0.2820 |
| Seven local signatures plus variation, depth 3 | 4,769 | **0.1851** | **0.2782** |
| Seven local signatures plus variation, depth 2 | 2,977 | 0.1913 | 0.2848 |
| AR(32) | — | 0.2352 | 0.3253 |
| Recurrent lens, full-history training | 2,563 | 0.2242 | 0.3148 |

The best signature variant lowered MAE by **38%** versus the global depth-4 signature, **21%** versus AR(32), and **17%** versus the recurrent lens on this shared test split. It also beat AR(32) on two further train/validation/test seed sets: signature MAE was 0.1809 and 0.1840, against AR MAE of 0.2317 and 0.2353. Those additional runs compare against AR on matching splits. The recurrent comparison above is only for the first split.

The streaming implementation keeps a 512-observation ring buffer, composes the seven signatures incrementally and refreshes them from the bounded history every 32 events to limit numerical drift. Its features matched the batch calculation within **1.43 × 10⁻⁶**. Here is single-event CPU update latency, including the signature work, periodic refresh and PyTorch readout. Each checkpoint times 256 updates after consuming the stated history length.

| Observations consumed | Next update p50 | Next update p95 | Numeric state arrays |
|---:|---:|---:|---:|
| 1,000 | 303.7 µs | 316.0 µs | 4,936 B |
| 10,000 | 318.6 µs | 327.0 µs | 4,936 B |
| 100,000 | 309.4 µs | 346.5 µs | 4,936 B |
| 1,000,000 | 302.4 µs | 311.6 µs | 4,936 B |

The run used Apple M2 Ultra, macOS 26.5, Python 3.11.15, PyTorch 2.9.1 and NumPy 2.3.5, with one PyTorch CPU thread. The 4,936 B counts the 512-value float64 ring buffer, seven float64 signature states and seven float64 variation accumulators. It excludes Python object overhead, model weights, temporary feature arrays and benchmark inputs. For comparison, the recurrent lens uses 292 B of tensor state and measured 44.5–47.0 µs per CPU update; the global depth-4 signature used 124 B and measured about 124–126 µs. The multi-window signature is more accurate here, with a larger state and roughly 6.8× the recurrent update latency.

The offline feature generator, online state and exact run commands are in [signature_windows.py](signature_windows.py). The selected quality run, latency measurements and two additional seed results are in [the latency results](results/signature_windows_latency.json), [seed 2026](results/signature_windows_seed2026.json), [seed 2036](results/signature_windows_seed2036.json) and [seed 2046](results/signature_windows_seed2046.json). Run the quality comparison with:

```sh
python signature_windows.py --depths 3 --windows 8 16 32 64 128 256 512 --include-variation --out rerun/signature_windows.json
```

Add `--benchmark-sizes 1000 10000 100000 1000000 --benchmark-samples 256` to measure streaming updates and write the timings to the JSON result.

Local windows are a plausible fit for regime switches because they keep recent path geometry distinct from older history. That design also appears in prior path-signature time-series work, though that paper evaluates classification rather than this forecasting task. [Morrill et al., *A Generalised Signature Method for Multivariate Time Series Feature Extraction*](https://arxiv.org/abs/2006.00873)

### First check on real streams

I ran the same one-step models on the public ETTm1 and ETTm2 transformer series. The ETT collection spans two years of measurements from two transformers at two stations; each point contains oil temperature (`OT`) and six load values. I used only `OT`, so the forecast is univariate. [Official dataset description](https://github.com/zhouhaoyi/ETDataset) · [Repository data license](https://github.com/zhouhaoyi/ETDataset/blob/main/LICENSE)

Each series has 69,680 15-minute observations. I used chronological 60/20/20 splits, normalized from training data, and formed non-overlapping 512-observation paths. Each path begins with a fresh model state and excludes its first 48 predictions from scoring. The test result aggregates 12,528 targets per series in Celsius.

| Series | Multi-window signature MAE / RMSE | Recurrent lens | Global signature depth 4 | AR selected on validation | Persistence |
|---|---:|---:|---:|---:|---:|
| ETTm1 | 0.2190 / 0.3280 °C | 0.2187 / 0.3281 °C | 0.2210 / 0.3293 °C | AR(1): 0.2186 / 0.3290 °C | 0.2167 / 0.3288 °C |
| ETTm2 | **0.1532 / 0.2133 °C** | 0.1678 / 0.2375 °C | 0.1718 / 0.2389 °C | AR(32): 0.1597 / 0.2302 °C | 0.2435 / 0.3661 °C |

The result is mixed in a useful way. On ETTm2, the multi-window signature reduced MAE by 4.1% versus AR(32) and 8.7% versus the recurrent lens. On ETTm1 it was essentially tied with AR and the recurrent lens, while simple persistence was slightly better. The plot shows how closely the one-step forecasts track the held-out temperatures; aggregate metrics come from all 27 held-out paths, not just the paths pictured.

I also timed the validation-selected AR update directly. It shifts the lag buffer and computes one dot product with the fitted coefficients. On the same M2 Ultra CPU, AR(1) on ETTm1 took **0.75–0.79 µs p50** with **8 B** of per-stream history; AR(32) on ETTm2 took **0.96–1.04 µs p50** with **256 B**. The p95 ranges were 0.83–1.00 µs and 1.00–1.33 µs, respectively, across 1,000 to 1,000,000 consumed observations. Coefficients are shared model weights, 16 B for AR(1) and 264 B for AR(32) in float64. That makes the multi-window signature about **300–400× slower** per update and uses much more per-stream state, while improving the ETTm2 MAE by 0.0065 °C and tying on ETTm1. For these one-step forecasts, AR is the stronger value choice.

![Held-out ETTm1 and ETTm2 oil-temperature forecasts](results/real_ett_forecasts.png)

The experiment trains each model from scratch and selects checkpoints on the validation segment. It is an initial real-data check within one application area. The script fetches the original CSVs from the [ETTDataset repository](https://github.com/zhouhaoyi/ETDataset) when they are absent, then writes full scores and data hashes to [real_ett_probe.json](results/real_ett_probe.json). Reproduce the model comparison and latency measurements with:

```sh
python real_signature_probe.py --datasets ETTm1 ETTm2 --out results/real_ett_probe.json --plot-out results/real_ett_forecasts.png
python ar_latency_probe.py
```

The optional plot needs Matplotlib. The two downloaded source CSVs are kept in `real_data/` locally and are not included in the ZIP package.

### Multivariate signatures and longer horizons

To test whether signatures benefit from load-to-temperature lead-lag structure, I next used all six load channels plus oil temperature as inputs. The signature path is `(time, six loads, oil temperature)`, truncated at depth 2 over windows of 16, 64, 256 and 512 observations. One shared readout predicts 15 minutes, 1 hour and 4 hours ahead. The ARX baseline uses those same seven channels, tests lag orders through 128 and ridge penalties selected on validation, and trains on every 15-minute anchor. Both methods use the same chronological splits and non-overlapping 512-observation paths.

| Series / horizon | Signature MAE across two initializations | ARX MAE |
|---|---:|---:|
| ETTm1, 15 min | 0.285 / 0.273 °C | **0.227 °C** |
| ETTm1, 1 hour | 0.477 / 0.504 °C | 0.494 °C |
| ETTm1, 4 hours | **0.978 / 0.977 °C** | 1.029 °C |
| ETTm2, 15 min | 0.249 / 0.220 °C | **0.166 °C** |
| ETTm2, 1 hour | 0.557 / 0.663 °C | **0.489 °C** |
| ETTm2, 4 hours | 2.027 / 2.287 °C | **1.746 °C** |

There is a narrow longer-horizon win: on ETTm1 at 4 hours, the signature lowered MAE by about 5% in both initializations. Its 1-hour result changed sides between runs. ARX won at every horizon on ETTm2 and at 15 minutes on ETTm1. The signature readout has 12,643 parameters; the selected ARX(128) models have 897 coefficients. So the evidence supports a possible benefit from trajectory structure at a longer horizon in one series, with ARX still the stronger general choice in this test.

![Multivariate ETT forecasts at 15-minute, 1-hour and 4-hour horizons](results/multivariate_ett_forecasts.png)

The full [probe script](multivariate_ett_probe.py), [seed 2026 results](results/multivariate_ett_probe.json), [ETTm1 second initialization](results/multivariate_ett_probe_seed2036.json) and [ETTm2 second initialization](results/multivariate_ett_probe_ettm2_seed2136.json) are included. Reproduce the main run with:

```sh
python multivariate_ett_probe.py --datasets ETTm1 ETTm2 --out results/multivariate_ett_probe.json --plot-out results/multivariate_ett_forecasts.png
```

### Noisier sensor check

I also tried the [UCI Air Quality dataset](https://archive.ics.uci.edu/dataset/360/air+quality), which contains hourly responses from a chemical multisensor device. I used `PT08.S1(CO)`, a raw metal-oxide sensor response rather than the reference CO measurement. The CSV has 9,357 timestamped rows and 366 missing target readings (3.9%). I did not impute those gaps. Each split keeps only complete, non-overlapping 128-hour chunks, yielding 32 training, 10 validation and 11 test chunks. The 11 test chunks contain 880 scored one-step targets after the 48-prediction warm-up.

| Model | Test MAE | Test RMSE |
|---|---:|---:|
| AR(32), selected on validation | **58.6** | **81.3** |
| Multi-window signature, depth 3 plus variation | 61.1 | 86.5 |
| Recurrent lens | 61.8 | 88.5 |
| Global signature, depth 3 | 63.7 | 91.1 |
| Persistence | 68.8 | 99.3 |

Values are in the sensor's response units. Across three neural training seeds on the same chronological split, the multi-window signature had MAE from **59.73 to 62.01** (mean **60.94**); AR(32) stayed at **58.63** and beat it in all three runs. The local signature beat the recurrent lens and global signature in all three runs. AR therefore remains the best value choice on this noisy stream, while local windows help relative to the learned memory models. The test set has 11 complete chunks, so the result is a small pilot.

![Noisy UCI air-quality sensor forecasts](results/noisy_air_forecast.png)

The [noisy-data script](noisy_air_probe.py) downloads the original archive if needed, rejects any chunk containing missing readings, and writes the exact split and scores to [seed 2026](results/noisy_air_probe.json). Results for [seed 2036](results/noisy_air_probe_seed2036.json) and [seed 2046](results/noisy_air_probe_seed2046.json) are also included. Reproduce the main run with:

```sh
python noisy_air_probe.py --out results/noisy_air_probe.json --plot-out results/noisy_air_forecast.png
```

The optional plot needs Matplotlib. The UCI archive stays in local `real_data/` and is not included in the ZIP package.

## Update cost

Measured on an Apple M2 Ultra, macOS 26.5 arm64, CPython 3.11.15, PyTorch 2.9.1 and NumPy 2.3.5. CPU uses one PyTorch compute thread, FP32, eager inference and batch size one.

| Observations consumed | Next update p50 | Next update p95 | Retained tensor storage | Full replay from zero |
|---:|---:|---:|---:|---:|
| 1,000 | 45.3 µs | 52.3 µs | 292 B | 1.25 ms |
| 10,000 | 45.2 µs | 46.1 µs | 292 B | 13.26 ms |
| 100,000 | 44.5 µs | 45.5 µs | 292 B | 126.96 ms |
| 1,000,000 | 47.0 µs | 52.1 µs | 292 B | 1,247.72 ms |

The benchmark actually ingests all one million observations with `step` in sequence, taking 46.25 s of cumulative ingestion time. At each checkpoint it branches from the state and times 256 subsequent single-event updates. Each replay timing is the median of three passes over the entire prefix in chunks of 256, with the same weights. Every checkpoint compares both the endpoint forecast and the full recurrent state.

The update timer starts with a tensor on the chosen device and ends once the forecast and new state are ready. It includes Python dispatch and device synchronization on MPS. Data generation, input transfer, alert callbacks and logging are outside the timer. Storage counts the backing storage of the three persistent tensors, excluding shared weights, Python objects, allocator overhead, replay workspace and the benchmark input fixture. For fixed dimensions the online path does the same work per event and retains the same tensors at every history length.

With the same checkpoint on MPS, single-event p50 was 589.8 µs at 1,000 observations and 596.2 µs at 10,000. CPU was faster for this batch-one workload. The MPS benchmark covers those two sizes. A separate 400-update MPS training run also completed with test MAE 0.2272 and RMSE 0.3189. [MPS training results](results/mps/experiment.json) [CPU samples](results/benchmark.json) · [MPS samples](results/benchmark_mps.json)

## Anomaly-triggered reactions

At event t, the policy compares the observation with the forecast issued at t−1. The 99.5th percentile of absolute errors on the separate calibration paths set a threshold of **1.2494**. Crossing it invokes a local callback with the observation, prior forecast, signed residual and threshold, then suppresses repeat requests for the next four events. The demo records these requests in a list.

| Index | Prior forecast | Observed | Signed error | Callback outcome |
|---:|---:|---:|---:|---|
| 128 | −1.272 | 3.986 | +5.258 | Injected spike |
| 273 | −0.893 | −6.349 | −5.456 | Injected spike |
| 378 | 0.167 | 1.552 | +1.385 | False positive against injection labels |
| 410 | 2.044 | 7.692 | +5.647 | Injected spike |

All three injections triggered on arrival. One ordinary observation also triggered. The forecast can overshoot after a spike because the model ingests the actual measurement. The cooldown suppressed immediate repeat requests. These four events illustrate policy behavior on one held-out series.

![Observed signal, prior forecast and four triggered investigations](results/reactions.png)

The seed, validation curve, baseline coefficients, per-regime scores, parity checks and alert payloads are in the [experiment results](results/experiment.json). A second CPU training run produced identical checkpoint bytes and metrics. Eleven tests passed on the M2 Ultra, including MPS gradient parity, causal forecast alignment, state persistence, event timing and cooldown behavior. [Test output](results/tests.txt)

To regenerate the optional figure from the included results, install `matplotlib==3.10.7` and run `python plot_demo.py`.
