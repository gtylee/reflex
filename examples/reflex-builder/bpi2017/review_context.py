"""Business wording for the BPI completed-application review example."""

from reflex.review_html import FeaturePresentation, ReviewDisplayContext

BPI_REVIEW_CONTEXT = ReviewDisplayContext(
    title="Which loan applications need a closer look?",
    purpose="Find unusual processing patterns in completed loan applications for manual review.",
    item_singular="application",
    item_plural="applications",
    normal_explanation=("REFLEX compares each case with earlier applications with similar processing patterns. "
                        "Typical values are comparisons, not limits."),
    reviewer_action="Check the process history and record whether the unusual pattern has a valid explanation.",
    caveat="A flag is not a judgment about the customer, an error, fraud, or a loan decision.",
    group_explanation=("Applications are compared with earlier cases grouped by similarities in process counts "
                       "and timing. These are statistical comparison groups, not customer types or risk ratings."),
    group_investigation=("Inspect the flagged histories in this group first. Check whether legitimately "
                         "complex applications account for the concentration before changing the review rule."),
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
