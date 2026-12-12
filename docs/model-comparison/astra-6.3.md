# REFLEX energy case: Astra 6.3

*Blind rerun · 97/100 · Passed independent review*

## What to check first

Check Depot C’s evening shift first. Five consecutive weeks from 24 February stood out even when the cutoff was raised from 10% to 20%. Before diagnosing equipment, verify meter allocation and what “operating hours” means: every weekly row reports more than 168 hours.

The question was which depot or shift merits a closer look. The synthetic dataset contains 120 weekly records: five depots, two shifts and 12 weeks from 6 January to 24 March 2025. Electricity intensity means total kWh divided by total reported production units. The report does not diagnose a fault, estimate savings or approve a live alert.

## Original findings and blind review

### Finding 1: supported

> Across all 120 site-shift-weeks, fleet electricity rose from 397,944.3 to 414,614.3 kWh while output fell from 69,175 to 68,898 units between the first and last six weeks. Of the rise from 5.753 to 6.018 kWh/unit, +0.148 reflects changed production shares at old shift rates and +0.117 reflects changed rates at later shares. All 120 rows report more than 168 operating hours.

**Independent reviewer:** Weeks 1–6 and 7–12 contain 60 rows each: 397,944.3/69,175 = 5.752718 and 414,614.3/68,898 = 6.017799 kWh/unit. Applying later production shares to old ten-cell rates gives +0.147856 kWh/unit; changing rates at later shares adds +0.117224, summing to +0.265080 (rounded +0.148/+0.117). All 120 reported operating_hours exceed 168; the minimum is 194.4. This is sequential accounting, not causal attribution, and hours may be aggregate resource-hours.

### Finding 2: supported

> Only Depot-C evening among ten site-shift pairs rose more than 10% in kWh/unit between six-week halves: 36,167.5 kWh / 6,664 units to 42,280.3 / 6,332 (5.427 to 6.677, +23.03%). Its kWh per reported hour rose 20.17% while units per reported hour fell 2.33%. The other nine changes in kWh/unit ranged from −3.19% to +2.65%.

**Independent reviewer:** Depot-C evening six-week sums are 36,167.5 kWh/6,664 units/1,680.7 hours versus 42,280.3/6,332/1,635.0. Thus kWh/unit rises 5.427296 to 6.677243 (+23.0307%), kWh/hour rises 21.5193 to 25.8595 (+20.1689%), and units/hour falls 3.9650 to 3.8728 (-2.3261%). The nine other site-shift changes range from Depot-A evening -3.1886% to Depot-B evening +2.6471%; none crosses +10%.

### Finding 3: supported

> Five of six later Depot-C evening weeks exceeded its first-six-week kWh/unit rate by more than 10%, consecutively from 24 February through 24 March. No other shift-site did so in 54 later observations. At 15% and 20% the same five remain. Comparing these final five weeks with the preceding seven, kWh/unit rose 26.72% there versus 0.98% on C days and 2.27% for the other four evenings pooled.

**Independent reviewer:** Using each site-shift first-six-week ratio as reference, Depot-C evening has five of six later weekly kWh/unit ratios strictly above 110%: 2025-02-24 through 2025-03-24, and each also exceeds 115% and 120%. None of the other nine cells has an above-110% week among its 54 later observations. The last-five versus prior-seven ratio rises 5.453578 to 6.910504 (+26.7151%); same weeks give +0.9848% at C day and +2.2671% pooled over other evenings.

## What the model flagged

One provisional review case across ten series. Five of 60 later weekly readings exceed their own historical rate by more than 10%. No automatic action.

- **Depot-C/evening/2025-02-24:** Weeks starting 24 Feb, 3, 10, 17 and 24 Mar: 7.11, 6.73, 6.55, 7.23 and 6.98 kWh/unit. Still elevated at the right boundary. Compare future persistence rules only on new weeks after verifying meter and product definitions.

## Questions the model answered

**Which site or shift changes in energy intensity should be checked?**

Across five depots each day and evening shift reports weekly electricity, production and operating hours. At Depot-C on evenings in the week of 10 February, 5,724.9 kWh accompanied 1,036 units: 5.53 kWh per unit. Comparing that shift to itself avoids treating a normally higher-use shift as a new problem. Check Depot-C evenings first. The fleet rate rose 4.61%, partly from production mix, but this one shift rose 23.03% against itself. Verify readings and batch comparability before inferring waste.

**How much of the overall change reflects where production was recorded?**

Just over half by holding old site-shift rates fixed first. Depot-D has the largest rise in absolute kWh but its output nearly kept pace. Ask planning to confirm whether output units are comparable across depots.

**Does the change persist in comparable weeks, and what could distinguish a new load from a reporting change?**

Yes within this extract. From 17 to 24 February, C evenings went from 6,359.5 kWh for 1,134 units to 7,232.8 for 1,017: 5.61 to 7.11 kWh/unit. The final five weekly rates have a median of 6.98 versus 5.48 in the prior seven; dropping any one late week leaves a pooled rise of 25.35–28.49%. First reconcile meter boundaries, then compare matched production and idle loads. If the rise survives both checks, ask facilities to inspect equipment logs.

## Explanations to check

**A larger share of production at historically intensive shifts could raise the pooled rate without a widespread deterioration.**

- What the data show: The resulting 5.901 kWh/unit explains about 56% of the rise arithmetically. D output rose from 13,607 to 17,428 units while cheaper-in-energy A fell from 13,761 to 10,322. This does not trace jobs moving.
- What to check: Apply each first-half site-shift rate to its actual later output; compare with both observed fleet rates.

**A common increase across the fleet could account for the aggregate rise.**

- What the data show: A and E fall in kWh/unit. D uses 28.65% more kWh but produces 28.08% more units, a rate rise of just 0.45%. C rises 12.64%. Check unit definitions with production planning before treating pooled rates as a like-for-like target.
- What to check: Compare all five sites and both shifts separately, keeping the same weeks.

**Lower throughput alone at unchanged electricity per reported hour could raise the C evening ratio.**

- What the data show: Throughput did fall, but electricity rose 16.90% despite reported hours falling from 1,680.7 to 1,635.0. A denominator-only explanation falls short on these records.
- What to check: Separate kWh/hour from units/hour for the same six-week halves and check total kWh.

**A change in product or equipment mix could legitimately require more electricity per unit on C evenings.**

- What the data show: C day rose only 2.23% in kWh/unit. That localises the contrast but does not identify a fault. If like-product comparisons erase it, revise the baseline instead of escalating.
- What to check: Compare C day and evening separately, then request equivalent batches and machine hours by product.

**A common weather or evening schedule change could lift several shifts together.**

- What the data show: Neither pooled comparator approaches the C evening change. Different exposures and changing peer weights mean this weakens but does not rule out a common driver.
- What to check: Compare both the same depot by day and the other evenings in the exact seven-versus-five split.

**A change in meter mapping or shift cutoffs could create a persistent step without a new physical load.**

- What the data show: C day six-week electricity barely fell (−0.57%) while C evening rose 16.90%, arguing against simple equal offset alone. Meter boundaries remain unknown. If the mapping changed, restate the series before any equipment review.
- What to check: Reconcile the evening and day allocations with independent site-meter readings and cutover logs around 24 February.

## Limits

- All dates are 2025 week starts, not arrival or completion timestamps. The supplied 12 weeks are fully used for exploration. No seasonal baseline, untouched test or real-time availability is established.
- Rates are ratios of sums. Adding production assumes comparable units and non-overlapping shift totals, not confirmed by this panel. Every row exceeds 168 operating hours: possibly summed machine or staff hours, not elapsed shift hours or a basis for inferring power. Confirm consistent allocation.
- No individual jobs, product mix, idle load, weather, tariff, meter map, equipment state or revision history. No causal diagnosis, savings, loss or operational authority. Complete keys do not prove complete capture.
- Ten series were inspected together. The five-week run is one serially related episode, not five independent validations. Thresholds and onset were explored here, not approved cutoffs. Confidence concerns recorded arithmetic only.

## Review outcome

- Outcome: 48/50
- Interpretation: 34/35
- Evidence: 15/15

All three reports passed the mechanical and replay checks. The reviewer graded the same frozen case without producer labels. This was one deliberately selected case with one submission per model, not a general model ranking.
