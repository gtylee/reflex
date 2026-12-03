# GDELT source profile and semantic interpretation

This example profiles two real GDELT 2.0 feeds from the same public 15-minute
batch: the Event export and the Global Knowledge Graph (GKG). It keeps
document-level news metadata and event-category records separate unless
measured evidence supports a join. It does not build an anomaly detector or
assert that extracted labels are facts.

## Reproduce the bounded sample

The saved run uses UTC batch `20261203210000` and the first 1,000 rows of each
feed as the deterministic profile sample. The fetcher scans both full
compressed batches for row and aggregate counts, preserves the original zip
archives, and writes header-normalized 1,000-row TSV samples.

```bash
uv run python examples/reflex-builder/gdelt-discovery/fetch_sample.py \
  --timestamp 20261203210000 \
  --output reports/reflex-experiments/gdelt-discovery/20261203210000 \
  --sample-limit 1000

uv run reflex ontology profile \
  --source reports/reflex-experiments/gdelt-discovery/20261203210000/normalized/events.tsv \
  --source reports/reflex-experiments/gdelt-discovery/20261203210000/normalized/gkg.tsv \
  --sample-limit 1000
```

The official files are tab-delimited and have no header despite their `.CSV`
suffix. The normalizer applies the ordered Event V2.0 and GKG 2.1 codebook
headers, assigns readable labels, and adds ISO-8601 UTC columns for compact
GDELT timestamps. Original timestamp fields and source values are retained;
untouched zip archives are under `raw/`. `header-normalization.json` records
the transformation and source/document URL fields. `manifest.json` records
source URLs, retrieval time, file sizes, SHA-256/MD5 digests, full batch row
counts, and the profile fingerprint.

Official references: [GDELT Event Codebook V2.0](https://data.gdeltproject.org/documentation/GDELT-Event_Codebook-V2.0.pdf), [GKG Codebook V2.1](https://data.gdeltproject.org/documentation/GDELT-Global_Knowledge_Graph_Codebook-V2.1.pdf), and the [CAMEO event-code lookup](https://gdeltproject.org/data/lookups/CAMEO.eventcodes.txt). The dictionaries define Event rows as coded dyadic actions with hierarchical CAMEO categories, and GKG rows as document-level extracted metadata. In GKG, source collection `1` means WEB, making `DocumentIdentifier` a URL for this batch.

## Deterministic profile

Batch retrieved from the official feed at `2026-12-03 21:00 UTC`:

| Feed | Full batch rows | Profile sample | Normalized fields | Key and time evidence |
| --- | ---: | ---: | ---: | --- |
| Event | 1,174 | 1,000 | 63 (61 source + 2 derived time fields) | `globaleventid` 1,000/1,000 unique; `event_day_utc` has 4 dates; `dateadded_utc` is one batch timestamp |
| GKG | 1,499 | 1,000 | 29 (27 source + 2 derived time fields) | `gkg_record_id` and `document_identifier` each 1,000/1,000 unique; publication and batch timestamps are constant in this export |

The profiler classifies numeric-looking taxonomy codes as categorical (so
leading zeroes are not numeric measurements), IDs as strings, and the added
UTC timestamps as ISO-8601 datetimes. No unit-name evidence was found. The
complete null counts, distinct counts, uniqueness ratios, timestamp evidence,
and unit hints for all 92 fields are in `source-profile.json`.

| Table / field | Profile type | Null rows | Distinct | Unique ratio | Evidence-only reading |
| --- | --- | ---: | ---: | ---: | --- |
| Event `globaleventid` | string | 0 | 1,000 | 1.000 | Candidate record identifier in this sample |
| Event `eventcode` | categorical | 0 | 78 | 0.078 | 78 action-code labels, not a numeric measure |
| Event `eventrootcode` | categorical | 0 | 19 | 0.019 | 19 broad category codes |
| Event `quadclass` | categorical | 0 | 4 | 0.004 | Four category codes |
| Event `dateadded_utc` | datetime | 0 | 1 | 0.001 | This export batch's single ingestion time |
| GKG `gkg_record_id` | string | 0 | 1,000 | 1.000 | Candidate GKG record identifier |
| GKG `document_identifier` | string | 0 | 1,000 | 1.000 | Unique document identifier in this sample |
| GKG `source_common_name` | string | 0 | 250 | 0.250 | Reused source labels across documents |
| GKG `themes` | string | 109 | 684 | 0.768 | Packed theme codes, not a scalar category |
| GKG `counts` | string | 911 | 73 | 0.820* | Packed per-document count annotations; sparse |
| GKG `tone` | string | 0 | 803 | 0.803 | Packed tone vector, not a simple numeric scalar |
| GKG `gcam_measures` | string | 0 | 802 | 0.802 | Packed coded measure values |

`*` Uniqueness is distinct non-null values divided by non-null rows. Null
counts are reported separately, so a sparse field may still have high
uniqueness among the rows where it is populated.

## Aggregate event categories

Counts below cover all 1,174 Event rows, not only the 1,000-row profile sample.
Root-code names use GDELT's official CAMEO lookup; QuadClass names come from
the official Event Codebook.

| Root code | Category | Rows |
| --- | --- | ---: |
| 04 | Consult | 323 |
| 01 | Make public statement | 175 |
| 05 | Engage in diplomatic cooperation | 93 |
| 02 | Appeal | 79 |
| 19 | Fight | 71 |

| QuadClass | Category | Rows |
| ---: | --- | ---: |
| 1 | Verbal cooperation | 736 |
| 4 | Material conflict | 176 |
| 3 | Verbal conflict | 135 |
| 2 | Material cooperation | 127 |

The GKG batch has 1,499 rows and 250 distinct source labels in the 1,000-row
sample. Frequent theme codes and full category counts are in
`aggregate-categories.json`. These describe one short feed window; they are
not event truth, source quality, or future outcomes.

## Join diagnostics

The generic REFLEX profiler accepted **zero** relationship hypotheses. Three
tempting links were separately measured without approval:

| Candidate | Measured overlap | Join result | Interpretation |
| --- | --- | ---: | --- |
| Event `dateadded_utc` → GKG `record_batch_time_utc` | 1/1 distinct values each; each field is only 1/1,000 unique | 1,000,000 row pairs | False key: shared batch time, not a document or event ID |
| Event `sourceurl` → GKG `document_identifier` | 159/230 event URLs (69.1%); 159/1,000 GKG IDs (15.9%) | 677 row pairs | Plausible partial document link, but below the 80% source-overlap floor; not staged |
| Event URL hostname → GKG `source_common_name` | 28/107 event hostnames (26.2%); 28/250 source labels (11.2%) | 1,392 row pairs | Publisher overlap is many-to-many; it does not identify the same document |

Exact URL overlap may warrant study over a larger aligned sample, but this
batch alone does not satisfy REFLEX's acceptance criteria.

## Luna's interpretation

The staged proposal is in
`reports/reflex-experiments/gdelt-discovery/20261203210000/luna-interpretation/interpretation-candidate.json`.
It maps two entities and proposes **no relationships**:

- `events`: coded event rows, separating event date from record-added time; hierarchical CAMEO action/base/root categories; four-way QuadClass; coverage counts; average tone; source URL; and theoretical impact score.
- `gkg`: document-level extracted metadata with record ID, publication time, source collection/name, document identifier, themes, document counts, tone, GCAM, and locations.

The proposal treats IDs as candidates, extracted metadata as signals rather
than facts, and GoldsteinScale as theoretical rather than an observed outcome.
It does not guess GKG tone or GCAM measure labels because those details were
not included in the model context. No actor names or raw URLs were sent to
Luna; its prompt received only focused field statistics, codebook notes, and
aggregate counts. All 92 fields remain in the local profile.

The successful `gpt-6-luna` call took 31.7 seconds (18,433 prompt and 1,389
completion tokens). It staged the proposal after clarifications. Two earlier
bounded attempts asked about sparse counts/source-collection semantics and
then proposed an unsupported source-field alias; REFLEX rejected both without
loosening validation. The final schema-only proposal awaits review. It created
no detector, threshold, approved join, or runtime Reaction.

Across the three bounded calls, usage is fully retained for the schema-rejected
draft and the successful draft: known subtotal 36,840 prompt tokens, 2,983
completion tokens, and 70.4 seconds. The first clarification-required call's
usage was lost when the later rejection report replaced it; the call log states
this limitation explicitly in `luna-call-log.json`.

## Run the semantic interpretation

```bash
uv run reflex ontology interpret \
  --source reports/reflex-experiments/gdelt-discovery/20261203210000/normalized/events.tsv \
  --source reports/reflex-experiments/gdelt-discovery/20261203210000/normalized/gkg.tsv \
  --goal "Explain general news metadata and aggregate event category fields; do not build a detector or infer a join." \
  --workspace reports/reflex-experiments/gdelt-discovery/20261203210000/luna-interpretation \
  --source-context-file reports/reflex-experiments/gdelt-discovery/20261203210000/semantic-context.txt \
  --focus-fields-file examples/reflex-builder/gdelt-discovery/focus-fields.txt \
  --sample-limit 1000
```

The focus list keeps model input small and avoids person/actor attributes. The
full profile still includes every normalized field. `interpret` stages a
semantic map when no join or detector is justified.
