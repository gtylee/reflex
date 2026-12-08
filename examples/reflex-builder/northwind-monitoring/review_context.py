"""Human-first Northwind wording for the shared review renderer."""
from reflex.review_html import FeaturePresentation, ReviewDisplayContext
from reflex.review_technical import TechnicalReviewContext


def review_context(package, report):
    peer_selected = bool(package.model["use_peers"])
    comparison = ("earlier orders handled by the same recorded shipper and with one or multiple lines. "
                  "Groups with too few examples use the pooled reference." if peer_selected else
                  "the median shipment time of all earlier completed orders. A more segmented shipper/size "
                  "comparison did not win the earlier training-only check.")
    source = report["source_mapping_receipt"]
    examples = report["flagged_examples_by_driver"]
    example = ""
    if examples:
        row = examples[0]
        observed, reference = row["feature_values"]["days_to_ship"], row["reference_values"]["days_to_ship"]
        score = row["score"]
        if score != max(0., observed-reference) or not score > row["threshold"]:
            raise ValueError("flagged example does not reconcile to the recorded one-sided score")
        example = f" Worked example: {row['subject']}, max(0, {observed:g} − {reference:g}) = {score:g} extra days, greater than cutoff {row['threshold']:g}."
    return ReviewDisplayContext(
        title="Which completed orders took unusually long to ship?",
        purpose="Review orders only after their shipment date is recorded. Prioritize unusually long order-to-shipment times.",
        item_singular="order", item_plural="orders",
        normal_explanation=f"REFLEX compares each completed order with {comparison} Typical values are comparisons, not delivery promises.",
        reviewer_action="Open the order header and detail lines, verify order and shipment dates, then check for a legitimate explanation. Record your judgement; no automatic action is taken.",
        caveat="Microsoft Northwind is a historical teaching sample, not real commerce. These are completed-order review leads, not early warnings, delivery SLAs, customer or carrier blame, or validated anomalies. Missing shipment dates are not scored.",
        group_explanation="The optional comparison groups use the recorded shipper ID and whether the order has one or multiple lines. These are statistical contexts, not carrier rankings. " + ("The peer candidate was selected." if peer_selected else "The simpler pooled candidate was selected."),
        group_investigation="Inspect the underlying examples and recorded dates before drawing conclusions or changing the review budget.",
        technical=TechnicalReviewContext(
            source_explanation=(f"Northwind has {source['orders']} order headers, {source['completed_orders']} recorded shipments and "
                f"{source['unavailable_shipment_date_count']} missing shipment dates. All six discovery CSVs were checked against "
                "the exact pinned source SQL. The discovery header extract lacks ShippedDate, so recover that field only from SQL. "
                "Five declared foreign keys were validated at their actual grains, including Orders.ShipVia to Shippers.ShipperID; "
                "aggregate distinct detail lines to one order rather than multiply header facts. Customer/product/supplier keys verify "
                "integrity; mutable catalog stock, supplier and price fields are not model inputs."),
            split_explanation="Order by recorded shipment completion date, keeping date ties together. A window may begin before a split date; "
                "only its completion makes the measured elapsed days available. No later completion contributes to fit, selection or calibration.",
            candidate_labels={"northwind.completed-order-delay@baseline-pooled-v1": "One pooled median",
                              "northwind.completed-order-delay@peer-carrier-size-v1": "Shipper and line-count medians"},
            candidate_comparison="Compare the median absolute prediction error in calendar days on the later training block. "
                "The simpler pooled reference wins ties. This measures fit to usual duration, not detection precision or causal accuracy.",
            grouping_explanation="The optional peers use recorded shipper ID (categorical, not ordinal) crossed with one versus multiple detail lines. "
                "Do not assign peers using shipment duration. Each supported group needs 20 fitting rows; otherwise use the pooled median. "
                "These groups are descriptive, not carrier performance grades.",
            scaling_explanation="No normalization or clustering is needed: every score is measured in excess calendar days. "
                "Line count and carrier ID are candidate grouping context only. They make zero direct contribution to the score.",
            score_explanation="Score = max(0, observed shipment days − the fitted median). Faster shipments cannot raise the score. "
                "All positive score contribution is the duration gap, not a causal explanation or probability." + example,
            cutoff_explanation="Fit the selected model on both training blocks, freeze it, then compute the empirical upper quantile on calibration only. "
                "A score strictly greater than cutoff is flagged; ties are not. The 5% target describes the calibration review workload, not a guaranteed future rate.",
            limitations="Historical teaching sample only. No anomaly labels or actual delivery timestamps. Missing shipment dates abstain. "
                "Line and shipper snapshot facts are assumed available by completion, but modification timestamps are absent. "
                "This cannot identify a delay while an order remains open, diagnose a cause or establish an SLA breach.",
            feedback_explanation="A reviewer can mark a finding useful, not useful or needs context and record a rationale tied to the exact observation "
                "and package. A change in the source mapping, median or review budget needs a new version, replay and explicit approval. "
                "The local demo uses scripted approval solely for replay; no human verdicts or external actions are fabricated.",
        ),
        features={"days_to_ship": FeaturePresentation(label="Order to shipment", title="Longer than typical shipment time",
            investigation="Verify the recorded order and shipment dates, detail lines and operational history. Unusual elapsed time alone does not explain a delay.",
            display_unit="days", decimals=1),
            "line_count": FeaturePresentation(label="Order lines", title="Order line context",
                investigation="Check detail line records, not order-level freight repeated by a join.", display_unit="lines", decimals=0),
            "shipper_id": FeaturePresentation(label="Recorded shipper", title="Shipper context",
                investigation="Check the recorded shipper ID. This is a category, not a performance rating.", display_unit="ID", decimals=0)},
    )
