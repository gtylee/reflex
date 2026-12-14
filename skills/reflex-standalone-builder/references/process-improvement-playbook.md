# Process improvement playbook

Use this when the business goal is to make a process easier, faster, more
reliable or less wasteful. The primary output is a measured description of
how work moves, where elapsed time accumulates, which patterns recur, and
which operational questions are worth checking. Do not turn a process
improvement question into generic outlier detection by default. An anomaly
score can be one comparator only when unusual individual cases are actually
the decision of interest.

Keep a compact answerability ledger and use the [data knowledge wiki
playbook](data-knowledge-wiki.md) when findings should persist. Source terms,
activity names and lifecycle values are evidence about the recorded system;
their real-world meaning remains a hypothesis until documentation or a
process owner confirms it.

## 1. Establish the process map from evidence

Profile the raw event log and write down the measured contract before naming
business stages:

- **Case key:** which field groups events, key uniqueness and missingness,
  and whether one case is one customer, application, request or something
  else. Confirm the meaning before making customer-level claims.
- **Activity:** source activity names, event volumes, transitions, ordering,
  and spelling/coding variants. Preserve source labels and maintain a
  separately versioned plain-language mapping. Do not silently merge names.
- **Lifecycle:** measured transition values (for example, `start`, `complete`,
  `schedule`, `suspend`, `resume`, `withdraw`, `ate_abort` or `unknown`),
  their counts, valid pairs and unpaired events. Use the values actually
  present; this list is illustrative.
- **Time:** parseable timestamps, timezone, ties, ordering conflicts, trace
  coverage and source-arrival limitations. Retain event time separately from
  analysis observation time.
- **Endpoints:** distinguish recorded last event, explicit terminal event,
  case still open at extract end, and user-confirmed process outcome. A trace
  ending in the file is not proof that its real case completed.
- **Other attributes:** field type, coverage, per-trace constancy, changing
  event-level values, scope and possible sensitive content. Do not use
  sensitive or outcome-like attributes as operational or individual risk
  predictors without a separately justified and authorized use.

Represent semantic mappings as **measured**, **hypothesized**, or
**user-confirmed** in the wiki and ontology. Record the supporting source
snapshot, time range, scope, confidence basis and provenance. Keep raw source
values out of general reports when they can identify a person, worker, account
or transaction. Use aggregate counts, synthetic examples and approved
redaction.

## 2. Define observed stages and workflow archetypes

Build case traces in event-time order with deterministic tie handling. Report
the rule for ties, missing timestamps, duplicate events, incomplete traces,
and invalid lifecycle pairs. Begin with observed activity sequences and
frequent variants; add a business stage only when an explicit documented or
confirmed mapping supports it. Keep unknown or unmapped activities visible.

For each stage/archetype show:

- number of cases and share of the eligible denominator;
- trace and event coverage dates, support, and completion/censoring status;
- entry, exit, repeat and skip counts using the exact measured rule;
- case time in the stage and time between stages, with median and tail
  percentiles where support allows;
- how many cases cannot be assigned or compared, and why.

Show common paths and a small number of safe, synthetic or redacted example
traces. Grouping rare paths can make a chart readable, but preserve their
counts and state the grouping rule. A frequent path is not automatically the
required path, and a missing event may reflect logging rather than skipped
work.

If a process model or conformance check is useful, compare the discovered
map against a confirmed reference process. Without such a reference, label
the result a discovered pattern, not a conformance violation.

## 3. Separate work, waits and unknown elapsed gaps

Elapsed time from one event to another is not automatically waiting time.
For each same-case interval, preserve its endpoints and call it an **observed
event-to-event gap** until evidence identifies what happened during it.

Use lifecycle pairing to estimate hands-on work only where start/end
semantics and pairing keys are defensible. Pair start and completion for the
same case/activity/instance (and resource when that matches the log's
contract); disclose unmatched starts/ends, overlaps, duplicate pairs,
clock ties and invalid negative intervals. Do not sum overlapping intervals
as single-person work. Treat lifecycle values such as `schedule` or
`withdraw` according to measured and confirmed semantics, not by their
English label alone.

Call an interval an **internal wait** or **customer wait** only when a
confirmed queue/ownership boundary, explicit status, message or other
evidence identifies who controls the next step. Otherwise retain it as an
unknown gap. Report at least:

1. measured paired active-duration totals and coverage, if lifecycle data
   supports them;
2. event-to-event elapsed gaps with no unsupported owner attribution;
3. explicitly evidenced wait durations, with the evidence rule and
   denominator;
4. unclassified time and missing/unpaired lifecycle coverage.

Do not imply that reducing an elapsed gap will reduce customer waiting or
end-to-end time unless both the wait meaning and proposed intervention are
supported.

## 4. Distinguish repeat work from ordinary process loops

Count repeats, revisits, reversals, reopenings and loops separately from
confirmed rework. Define each using a concrete trace rule: repeated activity,
return to an earlier stage, repeated submission, explicit correction/reject
transition, or a source-confirmed rework marker. State which rule was
measured and which meaning is only hypothesized. A repeated activity may be
ordinary iteration, mandatory review or a logging duplicate.

Compare repeat measures within reasonably supported workflow archetypes and
case cohorts. Report the numerator, eligible denominator, support, repeat
pattern, additional event count and associated elapsed time. Where cases are
comparable, measure the incremental elapsed duration and review/workload
associated with a repeat against cases without it. Use a simple matched or
stratified descriptive comparison first; use regression or causal methods
only with a defensible design and assumptions. Adjust for stage, case age,
calendar period, observed case type and other supported differences. Show
uncertainty and selection limits. Association is not proof the loop caused
delay; complex cases may both repeat more and take longer.

Keep a no-repeat or ordinary-loop comparator and include a sensitivity view
for ambiguous repeats. Do not call a pattern harmful, preventable or a staff
error without independent evidence and process-owner confirmation.

## 5. Describe outcomes without hiding censoring or selection

Separate fields and events that merely look outcome-like from confirmed
outcomes. Record their source name, values, timing and per-case coverage. Ask
what each outcome means, when it becomes final, whether it can change, and
which cases are included or absent. Until confirmed, call it a
**source-provided outcome-like field/event** and show only a descriptive
aggregate with the unresolved definition plainly attached.

For each outcome table give the count and rate over an explicit eligible
denominator, missing/unknown outcomes, open cases, observation window,
selection/filter rules and subgroup support. If cases are still in progress,
report them as censored/unfinished at the extract cutoff rather than as
failures or successes. If cases enter or leave the source selectively, state
how that could skew the aggregate. Do not infer a population-wide conversion
rate from a selected or incomplete log.

Use survival/time-to-event analysis only when event/censoring times and the
meaning of censoring are available. Use fixed-horizon outcome rates only
when all eligible cases had sufficient follow-up or censoring is handled by a
justified method. Otherwise report observed recorded patterns and the data
needed to support an outcome claim. These aggregates describe process
operations; do not make individual lending, eligibility, pricing or
protected-attribute decisions. Do not build protected-attribute prediction
models for this process-improvement task.

## 6. Identify and rank operational opportunities

Start with operationally interpretable opportunity measures, such as:

- cases traversing a stage, repeat pattern or gap category;
- paired hands-on duration versus elapsed gap, with attribution and
  unclassified coverage;
- end-to-end span for eligible cases and unfinished cases at cutoff;
- stage exits, reopens, source-provided outcome-like values and missingness;
- repeat/rework-associated incremental duration and additional touches;
- volume and duration by confirmed process archetype, calendar cohort or
  other justified peer group.

Rank candidate improvements using **volume × potentially affected time** as
a descriptive prioritization signal, alongside uncertainty, evidence of
controllability, feasible owner/action, review capacity and implementation
cost. Present a range or sensitivity analysis when the affected fraction or
time attribution is uncertain. Label the ranking a shortlist for
investigation, not a savings forecast or causal estimate.

For each leading opportunity, state the measured pattern, denominator,
uncertainty, affected cases (aggregate only), plausible operational action,
what evidence would verify it, and a focused question for the process owner.
Prefer checks such as “Does this event mark the application as ready for
customer information, or only queued for review?” Avoid asking the user to
choose a statistical method. Continue independent profiling while waiting
for answers.

## 7. Compare appropriate methods and report clearly

For a process-improvement goal, inventory and run all applicable process
methods before using a generic outlier score:

- variant/stage frequency, throughput and duration decomposition;
- paired lifecycle work-time measures and event-gap analysis;
- repeat/rework pattern counts with archetype-specific comparisons;
- confirmed-reference conformance checks, if a reference process exists;
- cohort/time comparisons and simple matched/stratified baselines;
- survival or fixed-horizon outcome analysis, only with valid outcomes and
  censoring support;
- process/sequence prediction only when a concrete future decision,
  point-in-time inputs, target and sufficient independent cases justify it;
- generic anomaly detection only where unusual cases themselves are the
  operational target, compared with interpretable stage/repeat rules.

For each candidate, record why it ran or did not, data support, denominator,
fit/compute cost, value to an operational decision and main limitation.
Never present a not-run method as a measured loser. Select the cheapest
adequate analysis for the stated question; if no feasible method establishes
the claim, say what can be answered now and what evidence is missing.

Lead the report/dashboard with the process question, source dates, what a
case represents (or that it is unresolved), eligible case/event counts,
stage map, wait/work/unknown distinction, leading repeat patterns, aggregate
outcome caveats, shortlist of operational questions and next actions. Include
an archetype/variant chart, stage/funnel counts, duration decomposition,
repeat/rework comparison and exception/coverage view where the data
supports them. Every chart names its unit, denominator, time range, support
and interpretation. Put exact formulas and evidence underneath. Do not
reveal row-level identifiers or imply a causal improvement.

## 8. Keep BAU checks proportionate

A lightweight handoff can track source freshness and fingerprint, new or
unmapped activities, changed lifecycle values, timestamp and pairing
coverage, open/censored-case share, stage volumes and durations, repeat rates,
and shifts in the leading supported archetypes. Set any pause/review
thresholds from the observed baseline and process-owner capacity. A material
schema, activity or lifecycle change marks affected wiki meanings stale and
requires review; it does not silently change the approved mapping or
intervention. Recompute aggregates deterministically on reviewed snapshots.
Do not run an LLM or retrain per event, deploy an external action, or let
aggregate process diagnostics decide an individual loan application.

## Synthetic verification cases

Test the workflow on clearly labeled artificial events, never as evidence
about the user's process:

- `start` and `complete` for one activity pair into a known 5-minute active
  interval; an unmatched start stays unmatched and is excluded from paired
  work totals;
- a 2-hour gap between activities remains unknown elapsed time unless a
  synthetic, explicit owner/wait event supports attribution;
- a repeated stage increments a repeat/revisit measure, but does not become
  confirmed rework without a synthetic correction/rework marker;
- a case without a terminal event is open/censored at the fixture cutoff and
  never counted as a completed outcome;
- a tied timestamp follows the declared stable event ordering and produces
  reproducible archetypes;
- unknown activity and lifecycle values remain visible in exception counts
  and do not disappear during stage aggregation.

For each fixture, assert denominators, sums, and expected exceptions by hand.
Label fixture outputs synthetic in reports and tests. Real source evidence
must remain separate.
