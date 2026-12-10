# Business investigation and independent verification

Use this loop for every application category: process, monitoring, forecasting,
reconciliation, quality, risk, and other business questions. The runbook's model
tournament remains required where candidate models apply; this loop makes sure
the application answers the business objective rather than stopping at charts
or a model score.

## Builder: explain the problem, then investigate until the decision is clear or evidence runs out

The report's mandatory opening section describes what it is trying to
understand and achieve, before charts or technical methods. In familiar
language, restate the business objective; describe the entity/process, source
population, time coverage and units; define what a successful outcome or
decision means; list the questions being answered and why each matters; and
define the outcomes and metrics and why they fit the decision. Separate the
intended investigation from what the available evidence can actually support.
The reader should know what the report is about and what action it could
inform before seeing a result.

This context is repeated at the start of **every analysis section, Lens, chart,
model and recommendation**, so each can be understood on its own. Start each
with a plain-language statement of: the business question and why it matters;
the population/entity, time window and units represented; the outcome or
decision it is meant to support; what its metric means and why it was chosen;
and what evidence would support or disconfirm the finding. Then give the
finding and implication. Each chart also names its axes and denominator; each
Lens/model explains its business purpose and why its method fits; each
recommendation describes the action, reach, owner and evidence that would
change it. Technical detail follows the business story. A report that presents
accurate numbers without describing what they measure and what decision they
inform fails review.

Keep **volume**, **incidence** (new events/cases per defined population and
period), **rate** (events per exposure/opportunity unit), and **duration**
(elapsed time among a stated eligible population) distinct. Name numerator,
denominator, exposure, time basis, unit, censoring and exclusions as
applicable; a percentage without its eligible population is not interpretable.
When attributing a total observed burden across stages, groups or causes, make
contributions mutually exclusive or explicitly account for overlap. Show the
allocation rule and reconcile component totals to the overall burden. If
overlap cannot be resolved, label the components as overlapping and do not
sum them or imply they are disjoint contributions.

1. **Translate the objective into decision questions.** State who may act, what
   they could do differently, when they must decide, and what a useful answer
   would change. Derive a small ranked set of substantive questions from
   observed data and the objective. Don't assume the provided headline is the
   only useful question.
2. **Map the process and population.** Identify the unit, lifecycle, stages,
   eligible population, exclusions, source coverage and denominator for every
   rate or comparison. Draw the evidence path from source records to the
   reported measure. Give counts at each filter/join; test duplicate expansion,
   missingness, selection, censoring and survivorship. Say who/time periods are
   represented and who is absent.
3. **Rank by materiality.** Prioritize findings by decision relevance,
   affected population, plausible magnitude, confidence and actionability.
   Separate a widespread modest issue from a rare severe one. Don't elevate a
   tiny subgroup because its percentage looks dramatic.
4. **Build competing explanations before interpreting a pattern.** For each
   material finding, write at least two plausible, testable explanations,
   including a measurement/process artifact where appropriate. State what
   evidence would distinguish them. A pattern or association alone does not
   establish cause.
5. **Compare like with like.** Stratify by meaningful, comparable groups and
   time periods or operating regimes. Show group size, denominator, coverage
   and uncertainty. Inspect individual case/event sequences, transitions,
   repeats and interactions when records have a lifecycle or dependencies.
   Explain why groups are comparable; identify mix changes and confounders.
6. **Use suitable quantitative checks.** Choose methods that match the unit,
   outcome, sampling and decision. Include baselines, uncertainty, sensitivity
   to definitions/windows/exclusions and relevant robustness or negative
   controls. Check leakage, missing-not-at-random risk, multiple comparisons,
   temporal dependence and small-sample instability as applicable. Distinguish
   prediction, association and causal effects. Make no causal claim without a
   design that identifies it and supporting assumptions.
7. **Name discriminating evidence and follow-up.** Say which next field,
   observation, comparison or controlled intervention could resolve competing
   explanations, who can obtain it, and what outcome would change the decision.
   Recommend bounded, reversible human-reviewed actions where evidence
   supports them. Estimate opportunity size only from observed counts/rates,
   explicit unit costs and stated reach/adoption assumptions; provide ranges
   and sensitivity, never invented savings.
8. **Iterate with a stopping rule.** Continue the highest-value check while it
   can change the decision and fits a declared time/compute/query budget.
   Stop when the decision is stable under reasonable alternatives, expected
   value of another check is low, or evidence/support is insufficient. Record
   the budget, iterations completed, unresolved findings, exact missing
   evidence and what decision is safe now. Don't call additional charts
   investigation by themselves. Avoid per-event LLM calls; the investigative
   loop is a bounded design/review activity and the runtime remains
   deterministic.

Each step must leave an auditable artifact: question/decision map, population
flow and denominator table, ranked finding ledger, competing-hypothesis table,
reproducible query or code plus data/version hashes, comparison and robustness
results, and action/uncertainty record. Cite the evidence ID in the report.
For material findings compare rival explanations and report robustness to
reasonable definitions, comparison groups, windows and exclusions. The report
must give a concrete example, a clear intervention or next check, and the limit
on what can be inferred. Descriptive statistics and more visualizations are
not substitutes for this work.

## Independent verifier: inspect, recompute, return, recheck

The verifier is a separate review pass, performed by a reviewer/model process
that did not author the analysis. It begins from the original objective and
source inventory, not the builder's conclusion. Independently inspect source
hashes and lineage, and recompute selected high-impact counts, joins,
denominators, rates and one or more representative case examples from raw data
using the saved query/recipe. Check that semantic mappings preserve grain,
units, lifecycle and eligibility; verify the population flow and exclusions.

Review that every objective has a covered, answerable question or a reasoned
insufficiency finding; material findings have competing explanations and
appropriate stratification, sequence/interaction checks and robustness work;
and model tournaments, where applicable, include defensible candidates and
reasons for omissions. Verify features precede outcomes, selection and
threshold calibration do not consume the independent holdout, and evaluation
support matches the claim. Reproduce key evidence from the recorded command in
a clean run when feasible. Inspect artifacts, test results, source digests,
queries and report readability. Check that every actionable claim is bounded
by evidence and that opportunity estimates expose assumptions.

Treat the opening and repeated business explanations as hard gates. Without
hidden context, ask a naïve reader to explain each analysis section, Lens,
chart, model and recommendation back in plain language: its question and why
it matters, population and time/unit, intended outcome/decision, metric and
why chosen, and evidence that would support or disconfirm it. The reader must
also explain what the result means for the actual business decision. If any
item cannot be explained from the report itself, fail it even if statistical
tests pass. Check that volume, incidence, rate and duration are not conflated;
independently recompute selected numerators/denominators and verify any
disjoint burden allocation reconciles without double counting. Compare rival
explanations and robustness evidence, rather than approving a completed
checklist. Missing context or evidence fails closed; send it back for repair
and repeat the reader and evidence checks.

Classify the review:

- **Pass:** sampled evidence reproduces, material checks are covered, claims
  are calibrated to evidence, and the report supports the intended decision.
- **Amber:** usable for a narrower/descriptive decision, but named evidence,
  support, comparison or human-readability gaps remain. State the safe scope.
- **Fail:** material integrity, leakage, denominator, reproducibility, claim or
  decision-use defects undermine the conclusion.

List concrete deficiencies with evidence and severity. Return amber/fail work
to the builder with the failed checks; the builder repairs it and the verifier
repeats affected checks and selected independent recomputations. Keep the
rounds and dispositions. Do not convert a completed checklist into a pass
without actually checking the underlying evidence. If data cannot resolve a
question, the verified result is the explicit insufficiency and next evidence
needed, not a forced answer. Report verifier scope and any checks not run.

## Synthetic acceptance fixtures

Use the companion synthetic fixtures and rubric tests in
`tests/test_investigation_verifier_fixtures.py` when changing this playbook.
The intentionally superficial report must fail; a causal claim without an
identifying design, a missing denominator and a threshold selected on holdout
must be rejected; chart context omissions, technical-first sections, and a
naïve reader unable to explain the decision must fail; overlapping burden
components must not be presented as disjoint; a well-supported aggregate with
an explicit narrower scope must pass; and a genuinely optional method may be
omitted only with a question-specific applicability reason. These fixtures
test the review contract, not business truth or a substitute for independent
verification on real data.
