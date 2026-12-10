# Business context, answerability and follow-up questions

Use this playbook after source discovery and whenever an important meaning or decision remains uncertain. It applies to onboarding, analysis, candidate selection, reports and iteration. Keep the project moving on work that does not depend on an answer.

## Maintain an answerability ledger

For each candidate business question, write down:

| Item | Record |
|---|---|
| Decision | What a person might do differently, and when they must decide |
| Current answer | What the available data can support now, in familiar units |
| Evidence and coverage | Source, time span, eligible records, missingness and group support |
| Not established | What cannot be inferred (for example cause, future risk, formal completion, or accuracy) |
| Required evidence | Exact added history, fields, labels, timing, key, or business definition needed |
| Safe next step | Analysis that can proceed now; any claim or action that must wait |

Check sufficiency against the question rather than a universal row-count rule. A large table can still have no usable outcome labels, no stable entity key, no decision-time snapshots, one observed cycle, or no comparable history. A small dataset may support a transparent exact check while being inadequate for a forecast or subgroup estimate. State observed support and uncertainty; do not invent a minimum-sample guarantee.

Common insufficiency checks:

- **No history or repeated cycles:** seasonal, trend, change and recurrence claims are unavailable. Say what a fixed rule or cross-sectional summary can do; request dated history covering the relevant operating cycles.
- **No trustworthy outcome label or label time:** predictive quality, precision and recall are unknown. Ask what counts as the outcome and when it becomes known; seek independently confirmed examples and retain a no-label descriptive option.
- **No order, availability time or as-of snapshot:** early warning cannot be reconstructed. Request event/arrival/availability times or point-in-time snapshots. A final case row cannot stand in for what was known halfway through the case.
- **No stable key or unclear joins:** case, customer, incident or reconciliation claims are unsupported. Ask which real-world item the identifier represents and request a reviewed key map or source reference.
- **Poor coverage or sparse groups:** name excluded periods/groups and abstentions. Request additional representative coverage or combine only when the business meaning warrants pooling.
- **Too few independent outcomes/events for the requested horizon or cohort:** show counts and broad uncertainty, avoid finely segmented claims, and offer a descriptive or pooled alternative.

Do independent profiling, data-quality checks, candidate inventory, and descriptive work while a semantic or data blocker is pending. Do not fabricate the blocked result or repeatedly ask the user to resolve a fact that the source evidence can settle.

## Ask questions that can change a decision

Ask in plain business language. First show the real example or measured fact that makes the ambiguity material. Rank questions by how much their answer changes the target, decision time, review action, acceptable misses, or required data. Ask a small prioritized set, not a schema interview. For each question:

1. Say what is known and show the concrete evidence.
2. Offer the plausible interpretations or choices and what each would change.
3. State a reasonable provisional assumption and the work that can proceed under it.
4. Ask for the business meaning, not column names, algorithms, or statistical choices.
5. When answered, record the decision and rerun the affected analysis; summarize the changed conclusion.

Examples:

- “This file ends when an application has no more recorded events; it does not say whether that means the application is complete. Should we review the time between the first and last recorded event, or can you provide the formal completion event? I can profile and compare trace patterns while that meaning is checked.”
- “Would a warning be useful while a case is still open, or only after it ends? A live warning needs timestamped case prefixes and a defined warning window; post-close ranking can use the completed trace. I’ll treat the current extract as post-close review until we establish prefix availability.”
- “There are 18 confirmed missed deadlines in the period. Should a warning 2 days ahead count as useful, or must it arrive 5 business days ahead to allow action? That changes the target window and how we score a warning.”
- “The extract contains 7 records in this customer segment. I can show the records, but a separate segment risk rate would be unstable. Should this be pooled with the broader region for an exploratory view, or should we wait for more history?”

Do not ask “Which model should I use?”, “Which fields should be features?” or “What metric do you prefer?” Translate these into the business tradeoff and recommend a defensible method based on the evidence.

## Iterate without moving the goalposts

Keep a short log of the initial interpretation, user clarification, resulting target/feature/time changes, and affected evidence. Treat a changed outcome definition, warning horizon, or review grain as a new experiment: redo the applicable candidate comparison and use fresh validation/holdout evidence. Do not tune against a repeatedly inspected holdout. If a clarification does not affect the current decision or result, record it and continue without rerunning unrelated work.
