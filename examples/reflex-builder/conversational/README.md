# Conversational REFLEX Builder (first pass)

This local CLI takes a JSONL event sample, records a goal, proposes a typed review-only threshold rule, replays it on the historical sample, shows flagged and unflagged examples and waits for explicit approval before saving. The payment and portfolio-news examples use the same conversation path and only choose host-registered review function references. No generated code or external action is run.

```bash
REFLEX_OLLAMA_MODEL=qwen2.5:7b uv run reflex builder \
  --sample examples/reflex-builder/conversational/payment-events.jsonl \
  --out payment-review.json
```

The CLI asks for domain, goal, rationale, source field, comparator and threshold. Review the replay, optionally type `refine threshold=150`, then type `approve`. Use `--model deterministic` for an offline walkthrough. `REFLEX_OLLAMA_URL` and `REFLEX_OLLAMA_MODEL` configure the optional local Ollama conversation endpoint. The current version uses the chat model to clarify phrasing only; the typed threshold fields remain explicit reviewer inputs.

For the other domain, use `news-events.jsonl`, select `portfolio-news`, field `headline`, comparator `contains`, and a phrase such as `Northstar`.

Approved JSON is a versioned authoring record, not a live Reaction deployment. Labels are not read by the builder, and the historical replay is descriptive rather than a validated performance estimate. Review budget currently means the sample event count; incident grouping and labeled precision/recall remain future work.
