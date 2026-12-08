"""Business wording for the BPI completed-application review example."""

from dataclasses import replace
from math import ceil

from reflex.review_html import FeaturePresentation, ReviewDisplayContext
from reflex.review_technical import TechnicalReviewContext
from reflex.review_visuals import BarChart, BarRow

BPI_REVIEW_CONTEXT = ReviewDisplayContext(
    title="Which loan applications need a closer look?",
    purpose="Review completed loan applications for unusual timing, offers or repeated work.",
    item_singular="application",
    item_plural="applications",
    normal_explanation=("The same six completed-case measurements, including elapsed time, determine the historical group. "
                        "Typical values are comparisons, not limits; this is not a like-for-like comparison using pre-known categories."),
    reviewer_action="Open the case history, check the unusual steps or waiting time and record whether follow-up is needed.",
    caveat="A flag is not a judgment about the customer, an error, fraud, or a loan decision.",
    group_explanation=("Applications are compared with earlier cases grouped by similarities in process counts "
                       "and timing. These are statistical comparison groups, not customer types or risk ratings."),
    group_investigation=("Start with the flagged cases in this group. Find out whether their extra work was necessary. "
                         "Do not change the review rule just to make every group's rate the same."),
    technical=TechnicalReviewContext(
        source_explanation=("The BPI Challenge 2017 source is a loan application event log. Group the timestamped event records "
                            "by application ID and construct one six-feature row after the case is complete. Exclude the "
                            "five outcome-status activity types (A_Cancelled, A_Denied, O_Accepted, O_Cancelled and O_Refused) "
                            "from feature construction and supporting evidence; completion time can still use the final recorded event. "
                            "The source includes activity and resource identifiers, not a diagnosis of workflow problems. "
                            "Total events equal distinct activity types plus repeated instances, so those three features represent an exactly redundant family."),
        split_explanation=("Split the applications in order of their completion time, keeping equal completion times together. "
                           "An application may have started before another block's completion date; the split is by completion, "
                           "not by the first event. Each case and its evidence belong to only one block."),
        candidate_labels={
            "bpi2017.application-process@pooled-v1": "One pooled reference",
            "bpi2017.application-process@clustered-v1": "Clustered peer references",
        },
        candidate_comparison=("The pooled candidate uses one historical median profile for all applications. The clustered candidate "
                              "learns several reference profiles, or centres, from the same scaled features. Compare their "
                              "median mean-absolute normalized reconstruction errors on the later selection block: how close "
                              "an ordinary case is to its fitted reference. Lower is better for that proxy. This selects a "
                              "better-fitting baseline, not a more accurate fraud or operational error classifier."),
        grouping_explanation=("For the clustered candidate, K-means learns up to four centres in the scaled six-feature "
                              "space from training data. At scoring time, assign the case to the centre with the smallest "
                              "mean absolute normalized distance. The corresponding reference values are that centre "
                              "converted back to original units. The same six measurements, including elapsed time, both assign the group and drive the score. "
                              "A longer case can move itself to a slower comparison group, reducing its time gap. These are not independently defined, pre-known peer groups. "
                              "A centre is a statistical summary, not a real application, business category, or explanation of why the journey was unusual."),
        scaling_explanation=("Hours and counts are not directly comparable. For each feature, use the training median "
                             "and a robust spread: 1.4826 multiplied by the median absolute deviation (MAD), which is "
                             "the median distance of the training values from their median. The factor makes MAD broadly "
                             "comparable to a standard deviation under a normal distribution. A zero MAD requires an explicit choice."),
        score_explanation=("For each of the six features, calculate the absolute gap between the observed value and its "
                           "assigned reference, divided by that feature's fitted scale. Average those six normalized gaps. "
                           "An individual contribution is its normalized gap divided by six, so the six contributions add "
                           "to the score exactly. A larger value means further from the historical reference; it is not a probability."),
        cutoff_explanation=("Set the cutoff at the upper empirical quantile of the separate calibration block "
                            "using the recorded target review rate. The model is frozen and a score strictly greater than "
                            "the cutoff is flagged; ties at the cutoff are not. The same cutoff applies to every peer group."),
        limitations=("This is a retrospective historical replay, not early warning while an application is still open. "
                     "The event log has no independent anomaly labels, so there is no measured precision, recall, or false-positive rate. "
                     "A fitted reference, an unusual duration, or a cluster imbalance does not identify a cause or prove an error. "
                     "New data or process changes can invalidate the historical reference and need validation."),
        feedback_explanation=("A human reviewer should confirm whether a flag was useful, not useful, or needs more context, "
                              "with a rationale. REFLEX can retain an append-only verdict against the exact observation, "
                              "Lens version and package digest. Evaluate such feedback separately; changing features, thresholds "
                              "or policies requires replay and approval rather than automatically rewriting the serving Lens."),
        score_decomposition="mean_absolute_normalized_distance",
        zero_scale_explanations={
            "offer_count": ("One offer is a natural count unit. The explicit one-offer scale avoids division by zero and "
                            "keeps the offer-count feature; it is not a measured spread. Reconsider this choice with reviewers "
                            "if offer-related flags dominate.")
        },
    ),
    features={
        "duration_hours": FeaturePresentation(
            label="Time taken", title="Unusual processing time",
            investigation=("Check the timestamps between steps for extended waiting periods, pauses, "
                           "or a legitimate reason for an unusually long or short journey."),
            display_unit="days", units_per_display_unit=24, decimals=1),
        "event_count": FeaturePresentation(
            label="Recorded steps", title="Unusual number of recorded steps",
            investigation="Check the sequence for repeated work, missing records or legitimate extra processing.",
            display_unit="steps", decimals=1),
        "activity_count": FeaturePresentation(
            label="Different step types", title="Unusual variety of steps",
            investigation="Check whether additional or omitted step types are expected for this application.",
            display_unit="step types", decimals=1),
        "resource_count": FeaturePresentation(
            label="Different staff/system IDs", title="Unusual number of recorded staff or system IDs",
            investigation="Check the recorded assignments and handovers, and whether the case legitimately needed more participants.",
            display_unit="IDs", decimals=1),
        "offer_count": FeaturePresentation(
            label="Offers created", title="Unusual number of offers",
            investigation="Check whether offers were revised or recreated, and whether the sequence makes business sense.",
            display_unit="offers", decimals=1),
        "rework_count": FeaturePresentation(
            label="Repeated steps", title="Unusual number of repeated steps",
            investigation="Check which workflow steps repeated and whether they were legitimate follow-ups or avoidable repetition.",
            display_unit="repeats", decimals=1),
    },
)


def context_for_report(report):
    """Use actual replay evidence for a short, truthful opening and workload."""
    from reflex.review_html import ReviewSummary

    warning_groups = {row["group"] for row in report.get("calibration", {}).get("groups", [])
                      if row.get("warning")}
    replay = report.get("replay", {})
    flags, total = replay.get("alert_count", 0), replay.get("observation_count", 0)
    groups = [row for row in replay.get("groups", [])
              if row["group"] in warning_groups and row.get("alert_count", 0) > 0]
    finding = f"{flags:,} of {total:,} marked."
    material_finding = None
    if groups and flags and total:
        group = max(groups, key=lambda row: row["alert_count"])
        material_finding = (f"One comparison group produced {group['alert_count']:,} of the "
                            f"{flags:,} reviews, from only {group['row_count']:,} of {total:,} applications.")
        finding += f" {group['alert_count']:,} from one group of {group['row_count']:,}."
    example = ""
    exemplar = next((row for row in report.get("flagged_examples_by_driver", [])
                     if row.get("principal_driver") == "duration_hours"), None)
    if exemplar:
        actual = (exemplar.get("feature_values") or {}).get("duration_hours")
        reference = (exemplar.get("reference_values") or {}).get("duration_hours")
        if isinstance(actual, (int, float)) and isinstance(reference, (int, float)):
            example = (f"One case took {actual/24:,.1f} days; the assigned reference was {reference/24:,.1f} days.")
    summary = ReviewSummary(
        purpose="Review completed loans for unusual waits, offers or repeated work.",
        finding=finding,
        normal="Groups use all six scored measurements, including duration, not pre-defined categories.",
        action="Inspect histories; decide whether follow-up is needed.",
        limit="Flags are not proof of error; no independent anomaly labels.",
        example=example,
    )
    charts = []
    group_rows = replay.get("groups", [])
    if group_rows:
        charts.append(BarChart("Which group is most often marked?", tuple(
            BarRow(f"Group {i}", 100 * row["alert_count"] / row["row_count"],
                   f'{row["alert_count"]:,} of {row["row_count"]:,} applications')
            for i, row in enumerate(group_rows, 1) if row["row_count"]), "%",
            "Share of later applications marked, not proven errors or a customer risk rating.",
            maximum=max(5,ceil(max(row["observed_alert_rate"]*100 for row in group_rows)/5)*5), lollipop=True))
    drivers = report.get("flag_drivers", {}).get("features", [])
    if any(row["principal_flag_count"] for row in drivers):
        charts.append(BarChart("What drove the reviews?", tuple(
            BarRow(BPI_REVIEW_CONTEXT.features[row["feature"]].label, row["principal_flag_count"])
            for row in drivers if row["principal_flag_count"]), "reviews",
            "Each marked application counted once, under its largest score contributor; not its cause."))
    if exemplar and isinstance(actual, (int,float)) and isinstance(reference,(int,float)):
        charts.append(BarChart("How long did one marked application take?", (
            BarRow("Recorded application", actual/24, exemplar["subject"]),
            BarRow("Assigned historical profile", reference/24)), "days",
            "The assigned profile is a statistical comparison, not a promised completion time."))
    return replace(BPI_REVIEW_CONTEXT, material_finding=material_finding, quick_summary=summary,
                   charts=tuple(charts))
