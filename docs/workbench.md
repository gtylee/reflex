# REFLEX Workbench

The Workbench is a local UI for authoring, reviewing, and managing multiple review-only REFLEX agents. It is a thin host over the existing Builder, the existing NYC taxi dataset adapter, and the portfolio news watcher. It does not add new scoring functions or external action capability.

## Start it

```bash
uv run reflex workbench
```

Open `http://127.0.0.1:8765`. The server accepts loopback addresses only. Use `--port 8766` if that port is already in use. Stop it with Ctrl-C. Agent records, versioned configurations, replay reports, news ledger copies, and approval state are stored under `.reflex-workbench/` in this checkout.

## Create a demo agent

Choose one of the available profiles:

- **Portfolio news** stages the registered portfolio exposure lens against locally saved article evidence. Once approved, it can poll the finance-news MCP in shadow mode; polling stores input and findings locally and makes no model call per story.
- **Payment exceptions** and **Portfolio news sample** use the existing conversational Builder on synthetic JSONL examples.
- **NYC taxi anomalies** uses the existing NAB adapter and the local `.reflex-nab/source/data/realKnownCause/nyc_taxi.csv` file. Install the NAB sample using the real-data Builder setup if the profile is listed as unavailable.

Enter a name, review goal, rationale, and calibration review budget. The deterministic option is the default and makes no LLM call during creation. Selecting Codex Luna makes one bounded conversation call on creation; it can summarize or ask a short question, while the executable proposal stays bound to the existing registered profile. An optional follow-up clarification is also bounded. The measured provider name, call count and token counts (when supplied) appear in Activity.

The replay view shows training, selection, calibration, and held-out counts for the NYC taxi profile, plus representative review and non-review examples. The Builder profiles show their historical sample replay and calibration summary. The news profile previews saved articles. Inspect the replay, examples, source IDs, and limitation note before approving.

## Approve and run

Approval writes a versioned review-only configuration. Synthetic and anomaly profiles can score a new event entered through the UI. The portfolio-news profile changes to shadow status; Run performs a bounded publisher poll (maximum five rows per selected publisher) and stores the source events, observations, and latest review queue in the agent's local ledger. No trades, messages, publications, or other external actions are performed.

The Evidence tab links finance stories to their publisher URLs and shows source event IDs. The Feedback tab lets a reviewer attach context to a selected saved event, stage a revised review budget, replay the candidate, and approve the resulting version separately. For the portfolio-news profile, feedback is constrained to an exact headline and portfolio-scoped correction. Anomaly sample labels are never used for fitting; the NYC taxi data provides broad anomaly windows rather than independent point labels.

## Limits

This is a local research workbench, not a production service. Agent records and plain-language conversation notes persist between server restarts. Dataset selection is limited to installed, listed profiles. The UI reports only counts and measurements produced by the existing adapters. A replay score is a review lead, not a verified anomaly, trading signal, or measured real-world performance claim.
