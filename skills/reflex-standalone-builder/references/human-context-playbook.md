# Explain REFLEX to a person who has never seen the data

**Assume no knowledge of the dataset, its columns, its process, statistics,
machine learning, or REFLEX.** Even a knowledgeable business owner may be
seeing this particular extract for the first time. Talk to an adult in
simple everyday words; use the clarity of explaining to a five-year-old,
not a childish tone. Technical detail is valuable, but it is the second
layer, not the entry ticket.

Every user-facing step, page, chart, finding, review card, approval prompt
and command result must stand on its own. Never rely on a previous tab,
a technical glossary, a chart legend or a quant to supply missing context.
Explain the following in this order, in words appropriate to the actual
source:

1. **What is this data?** What real-world thing does a row or group of rows
   represent? Where did it come from, over what dates, in what units, and
   what is missing? Show one actual, suitably redacted row translated into
   a sentence. Separate observed facts from guesses.
2. **What are we trying to learn?** Say why the question is useful and what
   a person could do with the answer. If no question was supplied, suggest
   two or three in plain words, with the evidence that suggests each; pick
   a reversible first analysis. Do not demand model choices or feature
   engineering knowledge from the user.
3. **What is normal, and who is being compared?** Give an example in
   business units. Explain each feature as the business measurement and
   how it was calculated from source events. Say whether a reference
   comes from past observations, a similar group or a fixed rule. Show
   the exact comparison and context; if unavailable, say so.
4. **What did we discover?** Put actual counts over denominators, what was
   not assessed, what was marked and how many cases enter the review
   queue. Explain important group or time patterns. Explain the flag in
   terms of observed versus expected, not merely a normalized score.
   Show one real flagged and comparable unflagged example. A flag
   is a reason to look, not evidence that someone did something wrong.
5. **Why trust this?** Say what data taught the model, what data tested it,
   what else was tried, and what you know versus do not know. Explain
   each metric in practical words and with counts: e.g. "Of 20 known
   problems, we found 15; 5 went unnoticed; reviewing 25 items found 15
   problems". This is an illustrative format, never fabricate counts.
   If labels are absent, say that true accuracy is unknown. Explain
   what was learned, when it fails and the cost of each alternative.
6. **What happens next?** Say what the reviewer should inspect and decide,
   what REFLEX does when the next record arrives, what happens on late
   or duplicate data, who acts on a pause, and whether it merely
   recommends review or actually changes anything. Explain the
   displayed live/replay status, last processed event and source bounds.

## Translate every technical concept that is material

Use business-language captions and refer to the concrete data. Keep precise
technical definitions, formula, inputs, units, parameter choices, thresholds,
the numerical worked example, source IDs and audit receipts in labelled
expandable details wherever needed. Every such detail still needs a short
plain-language introduction; an audit dump is not an explanation.

| Instead of leading with | Open with |
| --- | --- |
| "Grain: case" | "One dot is one completed application, not one mouse click or processing step." |
| "Ontology/cardinality" | "These are the things in the data and how they connect. One order can contain several order lines." |
| "K-means cluster 3" | "We grouped similar applications together; this group tends to have more handoffs. Here are two actual examples." |
| "Anomaly score exceeds 4.7" | "We marked this because it took much longer than comparable cases. Here are the recorded times, and why this difference crossed our chosen limit." |
| "Precision/recall" | "How much of the queue is useful? How many known problems did we miss?" |
| "Calibration/holdout" | "We set the review bar using earlier records and tested it on later records that were not used to choose it." |
| "BAU, cursor, deduplication" | "As new records arrive, the checker remembers where it stopped and does not ask you to review the same record twice." |

These examples are illustrative, not a schema to impose. Never claim a
group is meaningful, call an outlier harmful, invent a comparison,
or rename an unknown field as fact. If a material meaning cannot be inferred,
ask a single focused business question with a real example and what the
answer changes; keep uncertain mappings explicitly provisional. Do not
make the user do the profiling or choose an algorithm.

## Require evidence of comprehension

For each deliverable and approval stage, check whether a person unfamiliar
with the dataset could answer: what are we looking at, what does it mean,
why should I care, what did you find, what should I do, and what is not yet
known? For each actual chart also check the title, units, denominator,
comparator, time range and a one-sentence interpretation. An unexplained
field name, acronym, cluster ID, algorithm, metric, number, flag, or
status is a failed deliverable, not acceptable technical shorthand.
If a real lay reader has not tested it, say human acceptance is pending.
Keep technical detail accessible and accurate: do not trade away validation
or evidence in the name of simplicity. The 100-word first-screen limit
does not cap the context on later tabs or review cards.
