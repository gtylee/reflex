# Conversational REFLEX Builder

This local walkthrough authors a review-only detector from a historical JSONL sample. Both payment exceptions and portfolio news go through the same conversation, typed proposal, fit/select/calibrate, replay, refinement, explicit approval, package save/load, and new-event scoring lifecycle. Domain-specific data mapping lives in `src/reflex/builder_profiles.py`; the reusable fitting contract remains in `reflex.core.build_lens_package`.

## Run a demo

```bash
# Offline deterministic conversation
uv run reflex builder --model deterministic \
  --sample examples/reflex-builder/conversational/payment-events.jsonl \
  --out payment-review.json

# The portfolio-news sample uses the same workflow
uv run reflex builder --model deterministic \
  --sample examples/reflex-builder/conversational/news-events.jsonl \
  --out news-review.json

# Optional local Ollama conversation
REFLEX_OLLAMA_MODEL=qwen2.5:7b uv run reflex builder \
  --sample examples/reflex-builder/conversational/payment-events.jsonl \
  --out payment-review.json
```

The optional local chat endpoint defaults to `http://localhost:11434`; set `REFLEX_OLLAMA_URL` and `REFLEX_OLLAMA_MODEL` to override it. The model may clarify intent, but it does not supply executable code, candidate implementations, or a score cutoff. The operator selects one of the supported profiles and a declared source field, states the goal and rationale, and sets a target calibration review rate.

## What training does

The profile adapter maps payment `amount` to a numeric review signal. For news, it reuses the existing `assess_exposure` function from `reflex.experiments.portfolio_functions` to map mentioned companies to the sample's portfolio holdings and derives a numeric exposure value. This is feature extraction only: the news notification function is not called. Both adapters then emit the same normalized `EventWindowFeatures` schema, `review_signal`.

The Builder offers two simple candidates: a center based on the median and a center based on the mean. Each candidate is fitted on the earliest 60% of timestamp groups and compared on the next 20% using median absolute error. The winner is refitted using both those blocks. A frozen one-sided standardized deviation score is then calibrated on the final 20%, using only the requested review-rate budget to choose its threshold. Equal timestamps stay in one block so simultaneous events do not leak across fit, selection, and calibration. The package contains the candidate comparison, selected method, split counts and time bounds, threshold, requested rate, source fingerprint, and content hash. No evaluator labels are accepted or consulted.

The replay prints the selected candidate, its score on the selection block, the calibration target/count/threshold, the full-sample alert count, and representative alert/nonalert records with source event IDs. The historical full-sample alert rate can differ from the calibration rate because replay also scores earlier fit/selection records and the calibration set is small. The requested rate describes calibration, not a guaranteed production queue cap; monitor incoming volume and revise the rate if needed.

## Review, refine, and approve

At the CLI prompt, inspect the proposal and replay output. Use `refine review_rate=0.05` or update the goal, rationale, or supported source field to create a new version and refit. Type `approve` only when the evidence is understandable and the review-only behavior matches the intended workflow. Approval writes a versioned configuration and a separate portable lens package. Loading the approved record verifies package integrity and restores only the explicitly registered candidate library. New events can then be scored without retraining.

The resulting REFLEX `Reaction` and `FunctionRegistry` contain a fixed review function. It emits a finding with lineage and a simulated `review`/`record` disposition; no external action is enabled. This Builder is an inspectable research demo, not an expert-labeled evaluation or a production workload guarantee.

## Sample shape

Each JSONL row is an event object with a unique `event_id`, timezone-aware `event_time`, and profile-specific `attributes`. Payment rows provide numeric `amount`. News rows provide `companies`, `headline`, and a `portfolio_holdings` mapping of company names to exposure values. The sample examples are synthetic.
