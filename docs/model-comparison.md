# REFLEX model comparison: one energy operations case

**Check Depot C's evening shift first.** It used 23% more electricity per reported unit in the last six weeks than in the first six. Depot D used more electricity too, but its output grew 28% and its electricity per unit barely changed. Those are two different things to investigate: a change within one shift versus a change in where the work was done.

## What each report added

| Analyst | Blind score | What stood out | Review outcome |
| --- | ---: | --- | --- |
| [Luna](model-comparison/luna.md) | 90/100 | Found the right shift and showed that the fleet-wide rise was not uniform. | Repair required. The first-six-week maximum was 5.540 kWh/unit, not 5.526. All six later weeks still exceeded the corrected maximum. |
| [Sol 6.2](model-comparison/sol-6.2.md) | 97/100 | Explained what normal looks like: evenings already used more electricity per unit at all five depots. Depot C evening was unusual against its own reference, on both energy per unit and energy per reported hour. | First-pass end-to-end pass. |
| [Astra 6.3](model-comparison/astra-6.3.md) | 97/100 | Isolated five consecutive weeks from 24 February through 24 March, even at a stricter cutoff. Flagged that all 120 rows report more than 168 operating hours, so those hours should not be interpreted as elapsed shift time. | First-pass end-to-end pass. |

Both reruns found that changes in production shares explain roughly 56% of the recorded fleet-wide rise in energy per unit. This is an accounting decomposition, not evidence that particular jobs were moved or that inefficiency caused the remainder. The practical next step is to reconcile Depot C's evening meter and production figures around 24 February, then compare like-for-like batches before diagnosing equipment or estimating waste.

## How to read the result

The synthetic case contains 120 weekly aggregates covering five depots, two shifts and 12 weeks. All three analysts used the same frozen input, prompt and **experimental** investigation workflow. The original Luna submission was reused; Sol and Astra each had one independent rerun. A separate blind reviewer checked the claims against the raw records and scored outcome (50), interpretation (35) and evidence (15). All three submissions passed the mechanical replay checks; the Luna arithmetic error nevertheless required repair.

This was one deliberately selected case that the historical submission had failed. The reruns and the original were not executed in an identical harness. The comparison does not establish a general model ranking or isolate the model as the only variable. It does not promote the experimental workflow, validate a live alert, or authorise automatic action.
