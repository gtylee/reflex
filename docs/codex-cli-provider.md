# Codex CLI chat provider

Builder and Lab can use the local Codex CLI as a bounded conversation provider
with `--model codex`. The provider defaults to `gpt-6-luna` at low reasoning
effort and prefers the CLI bundled with the macOS Codex app. Set
`REFLEX_CODEX_CLI` to use another installed executable. It does not change
Codex's global configuration.

Each call starts an ephemeral `codex exec` process in a fresh temporary working
directory, ignores user configuration, disables the CLI shell tool, and
requests the read-only sandbox. The prompt is supplied through stdin; output
must match a strict JSON schema and is validated with Pydantic before
returning to REFLEX. REFLEX treats the response as text; it never runs it as
code. Builder and Lab validate any proposed field, candidate, or registered
function against their own fixed allowlists. The Builder intro prompt does not
include sample rows; the Lab prompts do not include event values or evaluator
labels. Chat messages are still sent to the configured Codex model, so use
Codex only for text the user intends to submit to that provider.

Limits are configurable per provider instance:

| Setting | Environment variable | Default | Allowed range |
| --- | --- | ---: | ---: |
| Per-call timeout | `REFLEX_CODEX_TIMEOUT_SECONDS` | 150 seconds | 1–300 |
| Call budget | `REFLEX_CODEX_MAX_CALLS` | 2 calls | 1–10 |

There is no automatic fallback. A missing binary, nonzero exit, timeout,
invalid JSON, or schema mismatch is reported as an error. The report includes
provider, model, CLI version, exit code, elapsed time, call count, and token
counts when Codex reports them. Diagnostic stderr and environment variables
are not copied into reports.

## Builder example

Run the existing 25-row synthetic payment sample. This uses one Codex call for
the brief introduction; the typed payment lens still comes from the registered
REFLEX template. The typed proposal is replayed on historical events and saved
only after the explicit `approve` response:

```sh
printf '%s\n' \
  'payment-exception' \
  'Review unusually high payment amounts' \
  'A rare large payment may deserve a human check' \
  'amount' '0.10' 'approve' |
  REFLEX_CODEX_MAX_CALLS=1 uv run reflex builder \
    --sample examples/reflex-builder/conversational/payment-events.jsonl \
    --model codex --out reports/reflex-lab/codex-cli-builder-smoke.json
```

## Lab example

Run the seeded synthetic payment comparison with 500 events and exactly two
Codex calls: one field-mapping choice and one selection from the registered
mean/median lenses. The event values and evaluator labels are not included in
either prompt. Labels remain held by the local Lab evaluator until predictions
are frozen.

```sh
REFLEX_CODEX_MAX_CALLS=2 uv run reflex lab \
  --synthetic-rows 500 --seed 41 --domain payment-exception \
  --model codex --out reports/reflex-lab/codex-cli-lab-smoke.json
```

## Smoke results from this checkout

The bundled `codex-cli 0.171.0-alpha.13.2` returned `LUNA_OK` in a separate
provider check. Both real workflows then completed successfully:

| Run | Provider calls | Data | Result |
| --- | ---: | ---: | --- |
| Builder | 1 | 25 synthetic payment events | Approved version 1; historical replay flagged 1 event |
| Lab | 2 | 300 fit / 100 selection / 50 calibration / 50 held out | Mapping and lens choice both passed validation; no tools or actions |

The Builder call reported 15,937 prompt and 44 completion tokens in 8.7 seconds.
Lab reported 31,881 prompt and 31 completion tokens across about 26.3 seconds.
The Lab selected `upper_mean`, while the training-only comparison selected
`upper_median`; on the feature-shift scenario both produced the same metrics in
this small smoke run (precision 0.85, recall 1.0, false-positive rate 0.091).
This only verifies the integration and is not evidence that Codex improves
detection.

The current CLI has a relatively large prompt overhead: these three short
responses consumed about 48k input tokens. Keep the call budget low when
testing, and review the token metadata in the output before using the provider
for larger workflows. Including the separate `LUNA_OK` provider check, all four
calls used about 63.7k prompt tokens and 92 completion tokens. See the [Builder output](../reports/reflex-lab/codex-cli-builder-smoke.json)
and [Lab output](../reports/reflex-lab/codex-cli-lab-smoke.json).
