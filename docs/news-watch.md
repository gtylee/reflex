# Portfolio news watcher

`reflex news-watch` polls public publisher feeds through the [finance-news MCP](https://github.com/jvenkatasandeep/finance-news-mcp/tree/7c45d35a44725e0713764643fe61bbb35be3abda) and writes a rolling brief for one portfolio. Holdings, weights and factor mappings stay local. The MCP receives only the publisher name and row limit.

## Setup

From the REFLEX checkout on macOS or Linux, install the optional client and the pinned server in separate Python environments. These are one-time commands.

```bash
uv sync --locked --extra news
git clone https://github.com/jvenkatasandeep/finance-news-mcp.git .reflex-news-mcp
git -C .reflex-news-mcp checkout --detach 7c45d35a44725e0713764643fe61bbb35be3abda
uv sync --directory .reflex-news-mcp --python 3.13 --frozen --no-install-project
```

## Read a brief

```bash
uv run --extra news reflex news-watch --portfolio examples/news-watch/portfolio.json
```

Open `.reflex-news-watch/brief.html` in a browser. The opening view gives an overall portfolio read-through with the lead event, largest mapped themes and manager agenda. Filter the queue by holding, open a story for its evidence, exposure map and manager review plan, or print the edition. Copy the generated agent research brief to hand off primary-source verification and deeper portfolio analysis. The self-contained page also works offline. Review-plan checkmarks stay in that browser's local storage. Each poll rewrites the HTML and `brief.md`. Reload the local page to see the next edition.

Add `--interval 900` to poll every 15 minutes until Ctrl-C. The process rereads the portfolio on each poll. Use `--source bloomberg --source ft` to select publishers, `--top 5` to change the review budget, or `--lookback-hours 72` to change the publication window. The default is the first 50 feed entries per publisher, a 48-hour window and up to eight ranked review items. The first poll can only see the items the feeds still carry.

Copy [the example portfolio](../examples/news-watch/portfolio.json) and edit its holdings. Use signed percentages of portfolio NAV, so a 5% short is `-5`. A partial book is supported. Each holding names the factors applicable to it. Each factor defines terms to find in feed text, why it matters to the book, and a review question. Edit those explanations when changing the holdings. Use `--out` to keep each portfolio's brief and history in its own directory.

## Conversational Builder and shadow mode

The Builder accepts a goal in plain language, then maps it to the one installed, registered portfolio-news lens. The model can summarize the intent; it cannot create functions or executable rules. The output is a versioned typed Reaction stored in the local SQLite knowledge ledger. Historical replay shows examples from the saved article ledger, but publisher feeds do not include expert relevance or outcome labels, so this preview cannot establish precision or recall.

```bash
uv run --extra news reflex news-watch builder propose \
  --portfolio examples/news-watch/portfolio.json \
  --goal "Surface portfolio-relevant issuer and factor news for a human review queue"
# Copy the returned candidate ID, inspect the historical replay, then explicitly approve.
uv run --extra news reflex news-watch builder preview \
  --portfolio examples/news-watch/portfolio.json --candidate reaction-...
uv run --extra news reflex news-watch builder approve \
  --portfolio examples/news-watch/portfolio.json --candidate reaction-...
uv run --extra news reflex news-watch builder poll \
  --portfolio examples/news-watch/portfolio.json --candidate reaction-... \
  --source ft --limit 5
```

Approval enables local **shadow mode** only. Polling stores feed editions, runs the deterministic registered lens and writes the local brief; it makes no model calls per story and has no trade, publish, or other external action capability. Repeating a poll is idempotent for the same article edition, including after restart.

Reviewer feedback can be staged against a saved event ID. The supported first-pass correction is deliberately narrow: suppress review for that exact headline, scoped to the current portfolio and an explicit date interval. Replay shows how many saved events it would affect. A separate explicit approval adds it to versioned local knowledge and increments the Reaction version; rejection leaves the active knowledge unchanged.

```bash
uv run --extra news reflex news-watch builder correction propose \
  --candidate reaction-... --event-id EVENT_ID \
  --context "This is a routine quarter-end seasonal filing."
uv run --extra news reflex news-watch builder correction replay \
  --portfolio examples/news-watch/portfolio.json --feedback feedback-...
uv run --extra news reflex news-watch builder correction approve \
  --portfolio examples/news-watch/portfolio.json --feedback feedback-...
```

The default conversation provider is the bounded local Codex CLI Luna provider. It is called only for a user-requested proposal or correction; its reply must pass a closed Pydantic schema and allowlist. Proposal calls receive the goal and registered-function description, not the portfolio contents or feed history. Correction calls receive only the exact evidenced headline and reviewer context. No credentials are written or returned in output. The preview, approval, replay, polling and scoring paths do not call the model.

## How to interpret the queue

- **Issuer catalysts.** Literal issuer names, aliases and case-sensitive ticker mentions identify positions. One- and two-character symbols require a cashtag or exchange prefix. Catalyst terms in the headline flag credit and liquidity, earnings, regulation, corporate actions, operations or management changes. A mention alone appears under *Other issuer mentions*.
- **Factor exposure.** A mapped term in the headline or feed description can surface a story even when it names no holding. The brief shows the matched term and each affected position. Gross weight sums absolute position weights once per holding. It measures the size of positions to review. Estimating a price move or P&L would require market sensitivities and a shock.
- **Ranking.** Credit and liquidity headlines with an issuer match come first, followed by other recognised issuer catalysts and then factor matches. Within each level, direct mentions, gross weight, publication time and a stable ID break ties. Matching and ranking use explicit rules. No historical PM decisions were supplied to estimate precision or calibrate the review budget.
- **Agent review plan.** Each ranked observation carries a four-step plan: verify the primary source, test the mapped thesis question, size sensitivity with approved risk data, and set a follow-up. The watcher performs the feed screen and exposure mapping; it does not verify filings, fetch market or consensus data, estimate P&L, or place trades. Queue tier is a ranking policy, not a loss probability.
- **Evidence.** Each article edition has a stable REFLEX native event and publisher link. Each match emits an observation referencing its source event and portfolio fingerprint. The DuckDB ledger and SQLite Reaction runs sit alongside the brief. Repeated polls preserve history and show the latest known edition for each publisher URL. Factor-only stories with the same positions and factors share a review item and retain their individual headlines and links. Issuer stories are grouped only when their headlines and exposure mappings agree. A review item includes up to four source links.
- **Coverage.** The MCP's empty result can mean a feed failure. The brief reports empty feeds, old items, invalid rows and future dates. When a feed drops out, the brief can still show earlier evidence inside the window. A one-shot run exits with status 1 if no feed supplied current articles. Continuous mode retries at the next poll.
