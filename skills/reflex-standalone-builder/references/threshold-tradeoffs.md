# Precision, recall and review capacity

## Decide what counts before looking at outcomes
Define a positive and a review unit (record, window, completed case, or grouped incident). For episodes, specify identity, time overlap, matching and deduplication rules in advance; report episode recall and first-hit delay separately from window recall and raw-record coverage. Count false-positive review cases as well as windows if flags are grouped. Do not treat unreviewed or unknown labels as negatives.

## Compare operating points
Keep the fitted score, feature recipes and peer references fixed. On a distinct representative labelled calibration/selection set, consider a grid of thresholds and report TP, FP, FN, TN, precision, recall, review counts/rates, subgroup support and, where meaningful, episode recall and detection delay. Include the existing cutoff, affordable alternatives and the best feasible point under the agreed capacity. Handle score ties explicitly. Plot precision versus recall and show workload at each operating point in plain language: "out of N review items, X were relevant; Y of Z known incidents were found." For rare incidents, do not rely on accuracy or ROC alone. If labels are scarce or synthetic, show denominators and uncertainty and avoid extrapolating precision to production.

Where business costs can be estimated, choose an operating point minimizing expected missed-incident loss plus triage cost and false-alert consequences, subject to applicable capacity and minimum recall constraints. If costs are uncertain, show alternative scenarios or a Pareto frontier and let the reviewer decide; never silently lower a threshold to meet a target. A small randomized, appropriately sampled review of non-flags can help estimate misses over time; retain labels and sampling probabilities, as reviewing flags alone cannot establish recall.

## Threshold versus feature problem
For a fixed score, compare each missed episode's highest causally available score against the normal-score distribution. If missed episodes outrank normal ones, a lower cutoff may recover them cheaply; if scores overlap, quantify the extra reviews required and consider more informative features only if worthwhile. Use first-hit time at each cutoff, not future information. A threshold-only revision is a versioned candidate, not an automatic runtime change. Compare old/new retained, removed and added alerts; record why the selected operating point is economically sensible.

Keep the final time-separated holdout untouched during all selection. A sweep after opening holdout labels is exploratory evidence only, not a new blind test. Freeze any revised cutoff before testing on a new independent holdout. If no independent labelled calibration set exists, use a declared workload-based cutoff and disclose that precision/recall cannot be optimized yet.

## Example
On a synthetic trade replay, a frozen score flags 5 of 7 episodes with 5 true and no false windows at a conservative cutoff. A lower cutoff retrospectively flags 6 of 7 with 7 true and no false windows; a further reduction recovers 7 of 7 with 10 true and 2 false windows, 12 reviews out of 3,211 windows. That is a modest workload trade-off, not proof that the revised threshold generalizes. Validate the revised choice on a fresh independently labelled time block.
