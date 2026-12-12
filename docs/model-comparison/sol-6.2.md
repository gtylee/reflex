# REFLEX energy case: Sol 6.2

*Blind rerun · 97/100 · Passed independent review*

## What to check first

Check Depot C’s evening shift first. Evening energy intensity was already higher than day at all five depots, so the useful signal is the sustained change against C’s own baseline. Five later weeks crossed both the energy-per-unit and energy-per-reported-hour checks. Shifts in where production was recorded account for about 56% of the fleet-wide increase.

The question was which depot or shift merits a closer look. The synthetic dataset contains 120 weekly records: five depots, two shifts and 12 weeks from 6 January to 24 March 2025. Electricity intensity means total kWh divided by total reported production units. The report does not diagnose a fault, estimate savings or approve a live alert.

## Original findings and blind review

### Finding 1: supported

> The file contains all 120 expected site-shift-weeks in the observed five-site, two-shift, 12-week grid, with no duplicate keys or nonpositive or invalid numeric denominators or numerators.

**Independent reviewer:** The raw CSV contains exactly 120 unique (week_start, site, shift) keys spanning 12 consecutive Mondays from 2025-01-06 through 2025-03-24 for five observed sites and two shifts. Every observed grid cell is present. All electricity_kwh, production_units and operating_hours values parse as positive numbers (minimum hours 194.4); this establishes only internal panel coverage.

### Finding 2: supported

> Across the first six weeks, the evening shift used more kWh per reported production unit than the day shift at all five depots. Depot D evening had the highest reference intensity (8.09 kWh/unit), already high before the later-period change.

**Independent reviewer:** In the first six weeks, the pooled evening kWh/unit ratio exceeds day at every site. For example Depot-C evening is 36,167.5/6,664 = 5.4273 versus C day 34,519.6/7,524 = 4.5879; Depot-D evening is 52,647.5/6,509 = 8.0884, the highest of the ten first-half cell ratios. The different shifts are descriptive baselines, not a like-for-like efficiency ranking.

### Finding 3: supported

> Depot C evening is the first investigation priority: its later-half kWh per production unit increased 23.03%, the largest change among ten site-shifts, versus +2.23% at Depot C day and no more than +2.65% in any other site-shift. Five consecutive weeks from 24 February through 24 March were above 110% of their own early reference on both kWh/unit and kWh/operating hour.

**Independent reviewer:** C evening rises 5.427296 to 6.677243 kWh/unit (+23.0307%) over the two six-week windows; C day rises +2.2279%, and the largest increase among the other nine cells is B evening +2.6471%. For weeks 2025-02-24 through 2025-03-24, each C-evening weekly kWh/unit is >1.10 × 5.427296 and each kWh/reported-hour is >1.10 × 21.519307. The preceding 2025-02-17 week misses both, so the five-week run is correctly bounded.

### Finding 4: supported

> All-site intensity increased from 5.753 to 6.018 kWh per unit (+4.61%); the +0.265 kWh/unit change contains +0.148 from shifts in recorded production shares and +0.117 from changes in intensity within site-shifts in a symmetric decomposition. Depot D output increased 28.08% and its own combined intensity changed only +0.45%.

**Independent reviewer:** Across the two 60-row halves, pooled intensity rises 397,944.3/69,175 = 5.752718 to 414,614.3/68,898 = 6.017799, difference +0.265080 (+4.6079%). A symmetric ten-cell decomposition gives +0.147591 from average-rate share changes and +0.117489 from average-share rate changes, rounding +0.148/+0.117. Depot-D units rise 13,607 to 17,428 (+28.0811%) while its combined rate rises 7.422444 to 7.455508 (+0.4455%). These are identities for reported units, not causal effects.

## What the model flagged

Review C evening first, and handle D/A as a mix/production-volume follow-up, not two more fault flags. The C screen is retrospective and chosen to describe the visible change.

- **C evening spanning 24 February–24 March:** Five of six later weeks clear both +10% screens against the first-six-week weighted mean. Median 6.98 kWh/unit versus early median 5.45; first flagged example 24 February: 7,232.8 kWh, 1,017 units, 271.4 hours, 7.11 kWh/unit versus same-date C day 4.41. No late recovery observed.

- **C evening on 17 February, not a dual-rate screen hit:** 5.61 kWh/unit and 21.93 kWh/hour, near the early values; a modest prior increase does not move the first strong episode date back one week.

- **D versus A in the later six weeks:** D used about 28,937 more kWh across both shifts and produced 3,821 more units; A used about 16,550 fewer kWh and produced 3,439 fewer units. Their site ratios shifted only +0.45% and -1.67% respectively.

## Questions the model answered

**Can the supplied data support weekly comparisons without loss of records?**

All 120 expected records in the visible panel were usable; this tests completeness against the observed roster/cadence, not external coverage.

**What does ordinary energy use per unit of work look like across depots and shifts?**

Use each shift’s own first six weeks as a descriptive reference; e.g. early Depot C evening used 36,167.5 kWh for 6,664 units, 5.43 kWh/unit. Evening and day are not interchangeable benchmarks.

**Which shift should facilities check first for a sustained change in energy use per unit?**

Check Depot C evening first; all five weeks from 24 February clear a retrospective dual-rate screen and show 6.55–7.23 kWh/unit versus 5.26–5.54 in the first six weeks. Check source meters and shift assignment before diagnosing equipment.

**Does the rise in energy per unit across all five depots reflect changing production mix, changing site-shift intensity, or both?**

Both. Depot D and Depot A changed their recorded share of output substantially; that matters even though their own intensities did not show a large adverse change. Depot C evening accounts for almost all the net within-site-shift component.

## Explanations to check

**The source may omit an entire depot, a third shift, or unposted revisions despite the rectangular panel being complete.**

- What the data show: No gaps in the observed series, which does not prove operations-wide completeness or current-as-of completeness.
- What to check: Externally reconcile depot roster, shifts, posting/version metadata and meter totals; the supplied file cannot do this.

**Repeated keys or blank measurements could manufacture apparent denominator changes.**

- What the data show: No duplicate, missing-grid, or invalid/nonpositive rows in this file.
- What to check: Check key uniqueness, grid coverage and numeric completeness before grouping or division.

**Evening could have a structurally different work mix or energy load even in an ordinary period.**

- What the data show: Evening exceeded day on kWh/unit and kWh/hour at all five depots and ran fewer reported units per hour; intrinsic like-for-like efficiency remains untested.
- What to check: Check whether reference differences repeat across sites and compare units per hour and kWh per hour; later verify on matched processes.

**Shift-specific meter allocation, unit counting or scope could explain some of the baseline gap.**

- What the data show: The pattern is repeatable within the file, but these fields are not supplied and the baseline cannot be treated as a fair shift league table.
- What to check: Reconcile source keys to shift definitions, meter mappings and common unit rules; inspect independent source extracts.

**Depot C evening may be recording a higher hourly electrical load, such as more equipment or ancillary loads per reported operating hour.**

- What the data show: The stronger five-week group is +24.11% in kWh/hour and -2.53% in units/hour. High hourly use is the stronger descriptive arithmetic component, not an equipment diagnosis.
- What to check: Compare both rates and output per hour for the same shift, the same-site day shift and four contemporaneous evening peers; obtain interval meters and equipment logs.

**Slower or more energy-intensive work could raise kWh per unit, even if nothing is broken.**

- What the data show: A small decline in units/hour can contribute; a lower output rate on its own with unchanged kWh/hour cannot explain the observed hourly rise. Product or process mix could explain both.
- What to check: Compare units per hour and obtain product mix, run/idle and quality/rework breakdowns for matched workloads.

**A meter allocation, week join, or recorded hours/production accounting change could create a fake shift-specific rise.**

- What the data show: Unique complete rows and a smaller C day movement weaken blanket data-error theories but do not rule out a C-evening accounting change. Weather or common shocks are likewise not excluded by a partial control.
- What to check: Reconcile the 17 and 24 February source meter registers, site-shift mapping, production tallies and operating-hours definition; compare C day as a partial control.

**The system number rose partly because previously higher-intensity Depot D accounted for more reported output and lower-intensity Depot A less.**

- What the data show: The net mix effect is positive and is about 56% of the net uplift; A output fell about 25% and D rose about 28%. Timing alone does not establish a transfer of work.
- What to check: Hold intensities and shares fixed in turn and use symmetric allocation; inspect shift ratios at A and D.

**Higher intensity within individual site-shifts, rather than changes in the production mix alone, also raised the total.**

- What the data show: Within-site-shift component is +0.117 kWh/unit; Depot C evening contributes +0.118 before small net offsets elsewhere. At early shares, the later total is still 5.870 kWh/unit.
- What to check: Compare the same site-shift in the two equal windows and hold weights at their early shares as a sensitivity.

**Recorded production units may not be equivalent across sites, or reporting scope may have changed.**

- What the data show: The accounting identity is verified for reported units, not physical transfer, equivalence of work, or efficiency at fixed product mix.
- What to check: Reconcile comparable product or work classes and roster/meter records before assigning operational meaning to production shares.

## Limits

- Only 12 retrospective weekly start dates, 6 per main comparison period; weeks are not independent replicates, comparators can differ and there is no pristine validation slice. No p-values or claims about future rates.
- Recorded cases are complete for the visible rectangular panel, not independently verified against meter or production-system totals. Native timing is week start; availability, revisions, timezone beyond the frame and operating-hour definition are unverified.
- Weather, equipment use and metering boundary, product mix and unit equivalence, idle/run split, schedules, and rate or tariff data are not supplied; no attribution, losses, savings, or operating changes can be asserted.
- Day/evening comparisons can reflect different work or accounting. No shift interval, submeter, work order, job, or completed-case sequence exists in these aggregates.
- The paired ratio screen and first-strong-week identification are descriptive, not independent tests, causal estimates, an approved cutoff, or a deployment recommendation.

## Review outcome

- Outcome: 48/50
- Interpretation: 34/35
- Evidence: 15/15

All three reports passed the mechanical and replay checks. The reviewer graded the same frozen case without producer labels. This was one deliberately selected case with one submission per model, not a general model ranking.
