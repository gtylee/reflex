# Can REFLEX carry pretrained TiRex state?

**Yes, at the recurrent layers of both releases.** I loaded both public checkpoints on CPU, retained state from all 12 layers and resumed inference. For a single target with fixed normalized patches, the resulting quantile forecasts matched public replay to the tolerances below. Reusing those states after appending new raw data gave different forecasts because the public preprocessing changed the representation of the prefix.

## Direct test with pretrained weights

The fixture extends a 192-observation prefix to 320 observations and adds a level shift of +2 to the appended segment. Both lengths are multiples of the models' 32-observation patch size. The reference is the unmodified public forecast method on the extended series. The probe compares all nine quantiles at all 32 forecast horizons, in original signal units, for a single univariate series.

| CPU experiment | Original TiRex | TiRex-2 |
|---|---:|---:|
| Recurrent state exposed | 12 sLSTM layers | 6 mLSTM and 6 sLSTM layers |
| Forward state tensor payload for this series | 98,304 B | 841,824 B |
| Max forecast difference, same tokens processed in two pieces | 0.000000 | 0.000904 |
| Max forecast difference, cache from earlier raw-history call reused | 0.231316 | 0.362581 |

In the first comparison, both pieces use the extended series' normalization. This is an offline control that isolates the recurrence. In the second, the cache is created when only 192 observations exist. The new observations are then processed using the extended context's normalization. For TiRex the overlapping normalized inputs shifted by up to 1.3111. For TiRex-2 the overlapping embedded tokens shifted by up to 13.1149. This experiment uses one deliberately shifted series. It demonstrates a counterexample to exact cache reuse, without estimating its typical forecast error. [Runnable probe](tirex_probe.py) · [Raw measurements and revisions](results/tirex_probe.json)

### Original TiRex

The pinned forecaster builds a stack of sLSTM blocks. A cell accepts and returns the four recurrent components. The enclosing layer returns the normalized hidden activations and discards the cell state. Its caller passes a fresh state. The probe hooks the cells to save and reinsert those tensors while leaving the learned operations intact. Per-layer state shape is `[4, 1, 512]` here. The model's context embedding API exposes hidden activations, which do not include the complete continuation state. [Model and forecast path](https://github.com/NX-AI/tirex/blob/10269ae7e48d13eff40f42529096fe7283f0dcf0/src/tirex/models/tirex.py) · [Block](https://github.com/NX-AI/tirex/blob/10269ae7e48d13eff40f42529096fe7283f0dcf0/src/tirex/models/slstm/block.py) · [Layer](https://github.com/NX-AI/tirex/blob/10269ae7e48d13eff40f42529096fe7283f0dcf0/src/tirex/models/slstm/layer.py) · [Cell](https://github.com/NX-AI/tirex/blob/10269ae7e48d13eff40f42529096fe7283f0dcf0/src/tirex/models/slstm/cell.py)

The probe enables dynamic padding and uses one output patch. The supplied raw window determines the mean and scale before patching. In ordinary operation the forecaster can also left-pad or truncate context, which changes the starting condition or grouping of historical values. [Tokenizer and scaler](https://github.com/NX-AI/tirex/blob/10269ae7e48d13eff40f42529096fe7283f0dcf0/src/tirex/models/patcher.py) · [Official docs](https://nx-ai.github.io/tirex/introduction) · [Pinned weights](https://huggingface.co/NX-AI/TiRex/tree/43ebaaff068c1390785c387b3e5178df3f4c92ca)

### TiRex-2

The public forecaster initializes its layer states on each call. Internally, supplying initial state makes the native mLSTM return its matrix, normalizer and stabilizer. The sLSTM supports a corresponding explicit state. The probe drives the existing blocks, preserves their output projection and uses the public postprocessing. It commits only observed patches. Future placeholders run on a disposable continuation. The univariate target goes forward in time. Known future covariates can also pass through a reverse cell, which complicates extending this demonstration to multivariate forecasts. [Public forward path](https://github.com/NX-AI/tirex-2/blob/758d6255624b562dc27cbc9250d86dd33f3ae946/src/tirex2/model/tirex2.py) · [Native mLSTM kernel](https://github.com/NX-AI/tirex-2/blob/758d6255624b562dc27cbc9250d86dd33f3ae946/src/tirex2/model/component/kernel/mlstm_native.py) · [Forward and reverse paths](https://github.com/NX-AI/tirex-2/blob/758d6255624b562dc27cbc9250d86dd33f3ae946/src/tirex2/model/component/bi_xlstm.py)

The probe disables test-time augmentation and uses minimal bucketed padding. The chosen lengths keep the patch origin fixed in both calls. The checkpoint normally supports context truncation and configurable augmentation. A forecast API with carried state would need defined behavior for scaling, partial patches, horizon branches, evictions and covariates. Freezing a scale from a causal initial window would make previously encoded observations reusable, and would define a forecasting policy whose accuracy needs its own evaluation. [Scaler](https://github.com/NX-AI/tirex-2/blob/758d6255624b562dc27cbc9250d86dd33f3ae946/src/tirex2/model/component/scaler.py) · [Pinned configuration and weights](https://huggingface.co/NX-AI/TiRex-2/tree/352636173653592b6dceb3fbeee9224ca97952a9)

NXAI documents that public `forecast` recomputes its effective context and lists incremental streaming under TiRex-2 PRO. The authors' edge paper reports 120 ms on a Raspberry Pi 5 for its forecast-refresh protocol. That published result and this project's M2 Ultra single-observation measurements cover different models, devices and work per call. [Official streaming guide](https://nx-ai.github.io/tirex-2/how-to/streaming/) · [TiRex-2 paper](https://arxiv.org/abs/2607.01204) · [Edge evaluation](https://arxiv.org/abs/2611.30404)

## Reproduce the probe

Use the Python environment from the README. This optional command installs the inspected code revisions. The probe downloads the pinned files from Hugging Face on its first run (about 460 MiB combined) and uses eager CPU inference. The REFLEX training and benchmark need neither package.

```sh
python -m pip install \
  'tirex-ts @ git+https://github.com/NX-AI/tirex.git@10269ae7e48d13eff40f42529096fe7283f0dcf0' \
  'tirex-2 @ git+https://github.com/NX-AI/tirex-2.git@758d6255624b562dc27cbc9250d86dd33f3ae946'
python tirex_probe.py --out rerun/tirex_probe.json
```

The probe also accepts `--v1-local /path/to/model.ckpt` and `--v2-local /path/to/checkpoint-directory`. Downloading via the official loaders and loading the same files locally produced identical probe results. The model checkpoint SHA-256 digests for this run were `b8c3f5a036c63272ce4b91c00187e26922a394cb6cb49d4e16db070ad0422314` (TiRex) and `17760e4eee4c14e0d8bad8b9d9ce6f5076aaeeb9d956a88b8e95cf1493a1c176` (TiRex-2).
