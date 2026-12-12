# Business investigation and independent verification

Use this loop for every application category: process, monitoring, forecasting,
reconciliation, quality, risk, and other business questions. The runbook's model
tournament remains required where candidate models apply; this loop makes sure
the application answers the business objective rather than stopping at charts
or a model score.

## Builder: explain the problem, then investigate until the decision is clear or evidence runs out

Before analysis, derive a beginner-facing business framing from the actual
ontology and available domain context. Explain who or what exists in the
records, how the entities and roles interact during a normal example, the
lifecycle and unit of an event, and when events occur or become known. State
the business outcome that matters and what problem REFLEX understands the user
to want solved. Explain in plain language why these data can or cannot answer
that problem. Base this framing on ontology evidence; distinguish confirmed
semantics from inferred hypotheses and cite the evidence for confirmed
meanings. Do not present an ontology proposal or relationship hypothesis as
approved fact. This is a connected human explanation, not a schema dump. Define
unfamiliar terms immediately and ask targeted questions when ambiguity could
change the framing, while continuing independent work that does not depend on
the answer.

Assume the reader has no shared context and has never seen this dataset. The
report's mandatory opening section first tells a short, concrete human story
of the domain or process: who or what is involved, what normally happens, and
one representative case/vignette that makes the records tangible. Define
unfamiliar event or workflow terms the first time they appear. Then explain,
before statistics or technical methods, what the report is trying to
understand and achieve. In familiar language, restate the business objective;
describe the entity/process, source population, time coverage and units; define
what a successful outcome or decision means; list the questions being
answered and why each matters; and define the outcomes and metrics and why
they fit the decision. Separate the intended investigation from what the
available evidence can actually support. The reader should understand the
domain, problem and possible action before seeing a number.

## First page: explain the overall picture

The first page is a self-contained plain-language executive summary, not a
table of contents or a table of metrics. From this page alone, an unfamiliar
reader must understand the business and objective, what normal behaviour or
the process looks like, what the evidence says is happening overall, and what
decision the report supports. Connect the dominant findings to their business
consequences. State the best-supported working explanation, clearly mark
unproven mechanisms as hypotheses, and name material unknowns. Finish with two
or three prioritized actions or checks. Make these a concise, connected
narrative before any metric table or technical details. This summary must
synthesize the detailed evidence faithfully; it is not a place to add new
claims.

This context is repeated at the start of **every analysis section, Lens, chart,
model and recommendation**, so each can be understood on its own. Start each
with a plain-language statement of: the business question and why it matters;
the population/entity, time window and units represented; the outcome or
decision it is meant to support; what its metric means and why it was chosen;
and what evidence would support or disconfirm the finding. Then give the
answer, interpretation and implication. Each chart also names its axes and
denominator; each Lens/model explains its business purpose and why its method
fits; each recommendation describes the action, reach, owner and evidence that
would change it. Technical detail follows the business story. A report that
presents accurate numbers without describing what they measure and what
decision they inform fails review.

For each material pattern, explain what REFLEX thinks may be happening in the
real process or phenomenon. Give a concise plain-language working theory of
the mechanism, explicitly labeled as a hypothesis unless a suitable causal
design supports stronger language. Connect it to concrete observed evidence,
including an understandable case or example; name evidence that contradicts
or weakens it; rank competing explanations by current support (including
measurement artifacts); and state what observation or result would change the
interpretation. Avoid sterile summaries such as “the metric increased” when
the user needs to understand the process behind the number. Do not fill gaps
with a confident invented story.

Close each finding with the specific unanswered questions or data needed to
distinguish the explanations and an actionable business next step appropriate
to the evidence. A next step may be a bounded human check, process-owner
question, data collection, or controlled evaluation; it must say what result
would change the decision. Keep the causal mechanism explicitly provisional
when it has not been identified. Put queries, formulas and statistical
diagnostics after this narrative, so technical detail supports rather than
replaces an explanation.

Order each narrative as **question → answer → why/interpretation → concrete
case or chart → action**. Use section titles to help navigation, but never use
compliance headings or a list of required fields as a substitute for a
connected explanation written for a person. Keep technical evidence, query
details and statistical diagnostics in a clearly labeled technical appendix
or expandable evidence section after the human-readable story.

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

## A metric must mean something to the business

Apply a business-meaning gate to every headline metric. Explain the metric in
intuitive human units and state its eligible denominator, an appropriate
normal comparator, the number/frequency of affected cases, and a typical
magnitude (median or useful quantiles where supported). Say why that scale is
material to a real decision and whether the pattern persists across periods
or episodes when the data can show persistence. Describe the normal process
first, then the exception, what the metric says about it, why it matters, and
what action is justified. If comparator, quantiles, materiality or persistence
cannot be established, say so plainly; do not fill gaps with assumed
baselines, costs or thresholds.

A relative excess-day aggregate or anomaly score may help rank cases for
inspection and may appear as a technical appendix measure. It is not itself
actual delay, time lost, money lost, or business harm. Never headline it as
such. Translate to real observed cases, counts, native units and defensible
comparators before making a business claim. If translation is not possible,
label the measure as a prioritization signal, state what it cannot tell the
reader, and narrow the action to checking cases rather than asserting loss.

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

Treat the opening and repeated business explanations as hard gates. The
verifier starts blind: assume no knowledge of this dataset or its statistics.
Check the pre-analysis business framing against the ontology, source evidence
and approved meanings: entities, relationship/role, lifecycle, event grain and
timing, business outcome, and answerability. Confirm that hypotheses are
explicitly marked and supported meanings have evidence references. Reject a
schema dump, unexplained jargon or any story that promotes a proposal to fact.
Ask a beginner to explain who/what exists, how they interact in a normal
example, what outcome matters, what the event records represent, and why the
data can or cannot answer the user's problem. Fail if that teach-back does
not follow from the cited ontology evidence.
Read the first page by itself before inspecting later sections. Conduct a
separate first-page teach-back: can an unfamiliar reader explain the business
objective and normal process, summarize the overall picture and dominant
findings, say why they matter, describe the best-supported explanation and
what remains unknown, and name the prioritized actions? Fail if the first page
does not stand on its own. Later sections cannot rescue it; a contents list,
metric table or disconnected collection of facts is insufficient even when
all individual values are correct.
Ask an unfamiliar reader to explain the workflow/domain, what happened in a
representative case, why it matters and what action follows. Then perform an
independent teach-back for each section, Lens, chart, model and recommendation:
the reader explains in their own words the question/answer, why it matters,
population and time/units, intended decision, metric, and what may be
happening. The reader must identify the proposed mechanism as a hypothesis
when appropriate, cite support and contradiction, name a competing
explanation and what would change their mind, and state the actionable next
step. They must be able to do this from the report alone. Reject a sterile
statistical summary, empty boilerplate (“more analysis is needed”), or a causal
story presented as fact without an identifying design, even if metrics and
tests are otherwise correct. If an item cannot pass the teach-back, fail it;
do not treat repeated templated language or a checklist tick as evidence of
understanding. For every headline metric, independently test whether its
business meaning is useful rather than merely mathematically correct. Ask the
reader to explain what it counts in human units, who/what is in the denominator,
what normal comparator it uses, how many cases and how often they are affected,
the typical case magnitude, why that scale matters, and whether it persists
when time evidence exists. Check that volume, incidence, rate and duration are
not conflated. Reject a relative excess-day aggregate or anomaly score
described as actual delay or loss; it may only prioritize review or sit in
technical evidence unless independently translated into observed native-unit
outcomes. Fail unsupported materiality or assumed baselines; narrow the claim
and action.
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
omitted only with a question-specific applicability reason. Sterile metric
summaries, empty boilerplate and an unsupported causal story must fail. The
opening-story fields represent domain context, a representative human vignette
and immediate definitions of event terms. First-page metrics-only and
table-of-contents examples must fail the separate summary teach-back; the
verified aggregate and insufficient-data examples show summaries that stand
alone without inventing certainty. A human-unit metric with denominator and
comparator is a positive business-meaning example; a score framed as actual
loss and a headline without a usable denominator/comparator must fail. These
fixtures test the review contract, not business truth or a substitute for
independent verification on real data.
