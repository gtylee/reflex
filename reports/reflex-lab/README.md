# REFLEX Lab Ollama sample runs

These reports record local runs of the bounded REFLEX Lab CLI against the two
25-row synthetic examples. They are reproducibility artifacts, not evidence of
real-world detection quality or a comparison against a general-purpose agent.

| Report | Domain | Provider/model | Input rows | Fit / selection / calibration / held out |
| --- | --- | --- | ---: | ---: |
| `payment-ollama.json` | Payment exception | Ollama / `qwen2.5:0.5b` | 25 | 15 / 5 / 2 / 3 |
| `news-ollama.json` | Portfolio news | Ollama / `qwen2.5:0.5b` | 25 | 15 / 5 / 2 / 3 |

## Calibration limitation

The requested alert rate is 10%. With only two calibration rows, the empirical
rate changes in 50 percentage point steps. The largest integer alert count
that does not exceed 10% is zero. Both reports therefore show
`inconclusive_insufficient_calibration_resolution`, a null threshold, and an
explicit `no_alert_abstain` policy. The policies abstain on all three held-out
rows in every stress scenario. The resulting 0% clean false-positive rate is
only a consequence of making no predictions; it does not show that the 10%
budget was calibrated or that anomalies were detected. In the injected
feature-shift and missing-field cases, the one labelled failure is undetected
because the policy abstains.

These examples are too small to estimate a useful alert threshold. A larger,
chronological calibration set is needed before comparing alert quality. The
stress-case labels are evaluator-side outcomes, separate from the event input
and exposed only after predictions are frozen.

## Reproduce

```sh
uv run reflex lab --sample examples/reflex-builder/conversational/payment-events.jsonl --domain payment-exception --model ollama --out reports/reflex-lab/payment-ollama.json
uv run reflex lab --sample examples/reflex-builder/conversational/news-events.jsonl --domain portfolio-news --model ollama --out reports/reflex-lab/news-ollama.json
```

The reports include Ollama-reported prompt and completion token counts when
available. These counts are not billing estimates. Model replies, provider
metadata, paired scenario metrics, and evaluator labels are retained in the
JSON so the run can be inspected; the examples and stress cases are synthetic.
