# Conversational Builder on real datasets

The `reflex builder --dataset ...` path uses the same review-first sequence for
NYC taxi demand, office temperature, and BPI Challenge 2017:

1. Read historical source data through an example-owned adapter.
2. Fit and select one of the existing example Lens candidates on earlier data.
3. Calibrate the review threshold on a later calibration slice.
4. Freeze the package, score a still-later holdout, and show flagged and normal
   examples with source evidence.
5. Save a versioned configuration only with `--approve`; later events can be
   scored from that saved package.

The dataset readers, feature meanings, peer grouping, process case lens, and
review policies remain in `examples/reflex-builder/`. `reflex.core` receives
only `EventWindowFeatures` and candidate libraries. The LLM does not generate
code, choose an unregistered function, receive evaluator labels, or trigger an
external action. A reviewer correction can propose a new review budget and
records the supporting event/evidence IDs, validity interval, source hash, and
provenance. It is replayed as a new version and does not replace the active
saved configuration unless the run is explicitly approved.

## Data sources and commands

Download the [pinned NAB taxi and office temperature CSVs](https://github.com/numenta/NAB/tree/ea702d75cc2258d9d7dd35ca8e5e2539d71f3140/data/realKnownCause)
and the [official BPI Challenge 2017 archive from 4TU.ResearchData](https://data.4tu.nl/articles/dataset/BPI_Challenge_2017/12696884).
The NAB anomaly windows are at the matching [pinned label file](https://github.com/numenta/NAB/blob/ea702d75cc2258d9d7dd35ca8e5e2539d71f3140/labels/combined_windows.json).
Keep source downloads outside the Git repository.

Run each proposal offline with the deterministic conversation provider:

```sh
uv run reflex builder --dataset nyc-taxi \
  --source .reflex-nab/source/data/realKnownCause/nyc_taxi.csv \
  --model deterministic \
  --goal "Review unexpectedly quiet half-hour taxi demand" \
  --rationale "Sharp drops may indicate incidents for a human to investigate" \
  --out reports/reflex-builder/nyc-taxi.json --approve

uv run reflex builder --dataset office-temperature \
  --source .reflex-nab/source/data/realKnownCause/ambient_temperature_system_failure.csv \
  --model deterministic \
  --goal "Review unusual high or low office temperatures" \
  --rationale "Extreme sensor deviations may indicate equipment or sensor issues" \
  --out reports/reflex-builder/office-temperature.json --approve

uv run reflex builder --dataset bpi2017 \
  --source ".reflex-bpi2017/raw/BPI Challenge 2017.xes.gz" \
  --model deterministic \
  --goal "Review completed loan applications with unusual process profiles" \
  --rationale "Unusual case complexity can help a process analyst choose cases to inspect" \
  --out reports/reflex-builder/bpi2017.json --approve
```

Defaults retain the example budgets: 1% of taxi readings, 5% of temperature
readings before its weekly case cap, and 2% of BPI application cases. Every
saved report includes split counts, a source fingerprint, the selected Lens,
calibration cutoff, held-out predictions, examples, and evidence. The package
has a matching `.vN.lens.json` file next to the approved configuration.

Score a new normalized event or completed case by referencing the approved
configuration. For example, a taxi input is JSON with `event_id`, timezone-aware
`event_time`, and `attributes.passengers`:

```sh
uv run reflex builder --model deterministic \
  --approved-config reports/reflex-builder/nyc-taxi.json \
  --score-new new-taxi-event.json
```

The temperature input uses `attributes.temperature`. BPI uses the six numeric
features in its example schema (`event_count`, `duration_hours`,
`activity_count`, `resource_count`, `offer_count`, and `rework_count`) plus
optional `evidence_ids`.

## Human correction and versioning

This replay narrows the taxi review budget from 1% to 0.5%. It links the
correction to a real source row, records provenance and validity, and creates
version 2. The original trained model and the held-out rows remain unchanged;
the candidate is rescored with the new calibrated budget.

```sh
uv run reflex builder --dataset nyc-taxi \
  --source .reflex-nab/source/data/realKnownCause/nyc_taxi.csv \
  --model deterministic \
  --goal "Review unexpectedly quiet half-hour taxi demand" \
  --rationale "Sharp drops may indicate incidents for a human to investigate" \
  --reviewer-context "Narrow the queue to the most extreme demand drops." \
  --correction-review-rate 0.005 \
  --correction-event-id "nyc_taxi/2014-11-01 00:00" \
  --correction-evidence "nyc_taxi/2014-11-01 00:00" \
  --out reports/reflex-builder/nyc-taxi-refined.json --approve
```

The report contains a before/after holdout alert count, thresholds, changed
event IDs, and the linked correction candidate. Since the taxi data uses broad
time-window labels, the evaluator then checks window coverage separately:

```sh
uv run python examples/reflex-builder/evaluate_nab_builder.py \
  reports/reflex-builder/nyc-taxi-refined.json \
  .reflex-nab/source/labels/combined_windows.json
```

This step runs after the Builder output freezes. NAB labels describe incident
windows rather than point-by-point truth, so window hits are not precision or
recall. BPI 2017 has no independent anomaly labels; its report intentionally
contains no accuracy claim.

## Run results in this checkout

The results below were produced from the datasets above with deterministic
authoring, actual example Lens candidates, and a chronological split. Fit,
selection, and calibration records precede the holdout. No label file was
loaded by Builder.

| Dataset | Fit / selection / calibration / holdout | Calibration flags | Held-out flags | Review workload | Label check after scoring |
| --- | ---: | ---: | ---: | --- | --- |
| NYC taxi | 4,132 / 1,063 / 709 / 4,416 | 7 at 1% before correction; 3 at 0.5% after (ties limit attainable resolution) | 628 before correction; 535 after | 133 grouped cases after correction | Both versions touched all 5 held-out NAB windows; 370 before and 351 after flagged points overlapped the windows |
| Office temperature | 2,758 / 710 / 473 / 3,326 | 23 at 5% | 205 point crossings | 57 candidate cases, 31 admitted under the 3-per-week cap, 26 suppressed | 8 admitted openings inside the single eligible broad window; that window was hit |
| BPI 2017 | 14,217 / 3,554 / 7,720 / 6,018 cases | 154 at 2% | 165 cases | 165 completed application cases | No independent anomaly labels; precision and recall unavailable |

The taxi correction reduced held-out flags by 93 (14.8%) and reduced flagged
points inside published windows by 19. It still touched all five windows. This
is a review-volume and window-coverage comparison; the 184 flagged points
outside those windows are unclassified, not known false positives. The office
temperature source has only one broad held-out incident window, so its hit
does not establish point-level detection accuracy. BPI process scores identify
unusual completed cases, not fraud or application faults.

Artifacts from the run:

- [Taxi approved v2 report](../../../reports/reflex-builder/nyc-taxi-approved.json)
- [Taxi correction replay and v2 package](../../../reports/reflex-builder/nyc-taxi-approved.v2.lens.json)
- [Taxi held-out window check](../../../reports/reflex-builder/nyc-taxi-evaluation.json)
- [Office temperature approved report](../../../reports/reflex-builder/office-temperature-approved.json)
- [Office temperature window check](../../../reports/reflex-builder/office-temperature-evaluation.json)
- [BPI 2017 approved report](../../../reports/reflex-builder/bpi2017-approved.json)
- [BPI 2017 label availability result](../../../reports/reflex-builder/bpi2017-evaluation.json)

The local Ollama endpoint was also smoke-tested. Its installed `nimble:latest`
model took about 112 seconds to answer a one-sentence prompt and returned only
`R`; the measured dataset runs therefore use the deterministic provider. The
adapter supports Ollama, but that local model output is not considered a
usable conversational result yet.
