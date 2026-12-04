# Real Codex Luna schema-evolution run

This bounded follow-up used only local synthetic account and transfer rows. It used the real `CodexCliChat` provider, not the offline test double. The only model calls were two explicit `stage` requests; no OpenAI API calls were made.

## Run and evidence

The workspace was `/var/folders/jv/hd_kl00j2hxfm6sn1phxsr1m0000gn/T/reflex-ontology-luna-rqfyrwze/workspace`. It contains the event ledger, state history, source profiles, rejected first request, and typed candidate. The candidate ID was `ontology-lifecycle-7ca5ef1270b184ed8342`.

The first request identified uncertainty and refused to stage. It asked whether the two `account_id` fields denoted the same concept and whether the intended cardinality was one-to-many; what unit `amount` used; what `status` values meant; and which timezone/event semantics applied to `occurred_at`. Repeating that identical request returned the same rejection and the same saved provider call record. The ledger contains exactly two authoring request/result pairs: the rejected initial request and the distinct clarified request. The duplicate did not add a request or invoke Luna again.

The synthetic schema then added `account_class`. The profile detected `schema_changed`. The second, and final, model call included explicit answers: the artificial account key is shared across files; the intended relationship is one account to many transfers; amount is synthetic USD; `settled` means completed and `review` means queued for human review; and `occurred_at` is the UTC submission time. It also said not to infer risk or priority policy from `account_class`.

## Actual semantic candidate

Luna mapped these eight physical fields:

| Entity | Field | Semantic interpretation |
| --- | --- | --- |
| Account | `account_id` | Artificial account identifier; same synthetic key as `transfers.account_id` per clarification |
| Account | `region` | Account region; precise value semantics undocumented |
| Account | `account_class` | Source-provided grouping; no risk or priority policy implied |
| Transfer | `transfer_id` | Artificial transfer identifier |
| Transfer | `account_id` | Artificial account key linking a transfer to an account |
| Transfer | `amount` | Synthetic USD amount |
| Transfer | `occurred_at` | UTC transfer submission time |
| Transfer | `status` | `settled` means completed; `review` means queued for human review |

The relationship candidate was `accounts.account_id` → `transfers.account_id`, with one-to-many cardinality. The profiler observed source match rate 0.667, target match rate 1.0, and target unique rate 0.667. Luna explicitly retained the relationship as a hypothesis: sample overlap and human clarification support the intended synthetic link but do not prove semantic truth. The staged ontology had no remaining open questions.

## Replay, approval, and evolution

Both deterministic dependent Reactions passed against the changed-schema profile:

- Field validation mapped all 8 physical fields to current source columns.
- Relationship validation replayed the one-to-many hypothesis, observed 2 matched account values, materialized 3 joined rows, and retained `truth_status: hypothesis; reviewer meaning remains unverified`.

The candidate remained inactive until the explicit `approve` command. After approval, adding `opened_at` caused another `schema_changed` result. Status reported the approved version did not match the current source/schema; replay exited 2 with `candidate is stale for the current source; stage a fresh semantic version`. No silent reuse occurred.

## Provider and test measurements

| Call | Result | Prompt tokens | Completion tokens | Model duration |
| --- | --- | ---: | ---: | ---: |
| Initial, unanswered semantics | Rejected with four questions | 16,398 | 900 | 23.343 s |
| Clarified, after adding `account_class` | Typed candidate staged | 16,535 | 727 | 27.167 s |
| **Total** | **2 actual calls** | **32,933** | **1,627** | **50.510 s** |

Provider was bundled Codex CLI `0.171.0-alpha.13.2`, model `gpt-6-luna`, reasoning effort `low`, read-only sandbox, maximum one model call per authoring Reaction. Both responses were valid typed outputs. Luna did not approve or activate the candidate; explicit human approval was still required. The full automated suite passed: **110 tests**.

## Downstream scoring limit

No downstream anomaly-scoring Reaction was run. This lifecycle candidate contains semantic mappings and a relationship, but no detection objective, numeric signal policy, or approved scoring profile. The existing `reflex ontology score` workflow requires those pieces and at least 12 joined observations; this fixture has only 3 joined rows. Inventing a policy or padding the fixture after approval would not be a valid demonstration. Stale ontology replay was verified directly instead. Normal runtime and the two dependent validation Reactions made zero model calls and no external actions.
