# REFLEX Lab seeded runs

These artifacts record paired, chronological runs on 2,000 seeded synthetic
events per domain. Each run uses 1,200 fit rows, 400 selection rows, 200
calibration rows, and 200 heldout rows. Ollama runs used the locally configured
`qwen2.5:0.5b` model; deterministic runs used the fixed test double. Both
domains have both provider reports:

| Domain | Ollama | Deterministic |
| --- | --- | --- |
| Payment exception | `payment-ollama-2000.json` | `payment-deterministic-2000.json` |
| Portfolio news | `news-ollama-2000.json` | `news-deterministic-2000.json` |

Each report retains provider metadata, model reply validity, token usage where
reported, calibration status, scenario predictions, and metrics. A malformed
bounded Ollama reply is treated as an abstention. The free-form classifier is
an explicitly labeled canned test double, not a general-agent baseline.

## How to reproduce

```sh
uv run reflex lab --synthetic-rows 2000 --seed 23 --domain payment-exception --model ollama --out reports/reflex-lab/payment-ollama-2000.json
uv run reflex lab --synthetic-rows 2000 --seed 23 --domain portfolio-news --model ollama --out reports/reflex-lab/news-ollama-2000.json
uv run reflex lab --synthetic-rows 2000 --seed 23 --domain payment-exception --model deterministic --out reports/reflex-lab/payment-deterministic-2000.json
uv run reflex lab --synthetic-rows 2000 --seed 23 --domain portfolio-news --model deterministic --out reports/reflex-lab/news-deterministic-2000.json
uv run python examples/lab_feedback_demo.py
```

## Limits on interpretation

The seeded inputs are deliberately varied and span more than a year. They
include periodic payment seasonality, changing portfolio overlap, source mix,
missing measurements, and injected feature shifts. The evaluator labels are
created after the event inputs and policy predictions; they do not enter the
authoring prompts, fitting, lens selection, or calibration. The score reports
still show that feature-shift recall is not the same as general anomaly
detection, and clean false-positive rates vary across scenarios.

The requested calibration rate is 10%; 200 calibration observations make that
budget resolvable to 20 alerts. This does not guarantee 10% false positives on
future data. In particular, the selected threshold can behave differently
under shifted distributions. Synthetic metrics do not estimate production
performance. Ollama's constrained field mapping and condition choice are not
evidence that a general-purpose agent outperforms a controlled baseline, and
no external tools or actions are available in this harness.

The reviewer-feedback example uses human context to propose one registered,
typed quarter-close condition. The candidate stays pending until heldout replay
is recorded and a reviewer explicitly approves it. Its example lowers heldout
false-positive rate from about 0.75% to 0% while reducing recall from 100% to
about 91%; the change is therefore a tradeoff, not a demonstrated net gain.
Feedback and the resulting version history are stored in REFLEX's audited
`knowledge` namespace. Evaluator labels are used only for replay scoring.
