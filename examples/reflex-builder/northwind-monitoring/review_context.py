"""Human-first Northwind wording for the shared review renderer."""
from reflex.review_html import FeaturePresentation, ReviewDisplayContext, ReviewSummary
from reflex.review_technical import TechnicalReviewContext
from reflex.review_visuals import BarChart, BarRow, FlowChart, FlowStage


def workload_summary(report):
    replay = report["replay"]
    source = report["source_mapping_receipt"]
    return {"eligible": replay["observation_count"], "eligible_unit": "later completed orders",
            "point_flags": replay["alert_count"], "queued": replay["alert_count"],
            "queued_label": "orders to review",
            "abstained": source["unavailable_shipment_date_count"],
            "abstained_label": "source orders missing shipment date"}


def review_context(package, report):
    peer_selected = bool(package.model["use_peers"])
    comparison = ("earlier orders handled by the same recorded shipper and with one or multiple lines. "
                  "Groups with too few examples use the all-order comparison." if peer_selected else
                  "the middle (median) shipping time of earlier completed orders. Comparing separately by shipper and order-line count "
                  "did no better on the later training check.")
    if not peer_selected:
        usual = package.model["pooled"]["median_days"]
        comparison += (f" The learned usual time is {usual:g} calendar days; "
                       f"review an order only if it took more than {usual+package.threshold:g} days "
                       f"({package.threshold:g} extra days).")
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
    flagged = sorted(report["flagged_examples"], key=lambda row: -row["score"])
    elapsed = [row["feature_values"]["days_to_ship"] for row in flagged[:3]]
    durations = [f"{days:g}" for days in elapsed]
    shown = (", ".join(durations[:-1]) + " and " + durations[-1]
             if len(durations) > 1 else (durations[0] if durations else ""))
    actual_example = (f"The marked orders took {shown} days."
                      if elapsed else "No later completed order crossed the cutoff.")
    usual_text = (f"Usual shipping time was {usual:g} days; review only if over {usual+package.threshold:g} days."
                  if not peer_selected else "Compare each order with the recorded reference for similar shipments.")
    audit_rows = report.get("candidate_audit", {}).get("results", [])
    losses = [row["median_absolute_error_days"] for row in audit_rows]
    finding_text = (f"All {len(losses)} comparisons had a typical estimation error of {losses[0]:g} days; retain the simpler one."
                    if len(losses) >= 2 and len(set(losses)) == 1 and not peer_selected else
                    "Earlier completed orders provide the selected review reference.")
    charts = []
    if flagged:
        charts.append(BarChart("How long did the marked orders take?",tuple(
            BarRow(row["subject"],row["feature_values"]["days_to_ship"],
                   reference=row["reference_values"]["days_to_ship"] if peer_selected else None)
            for row in flagged[:3]),"days",
            "The typical shipping time is a historical comparison, not a delivery promise.",
            reference=None if peer_selected else usual, reference_label="Usual shipping time",
            cutoff=None if peer_selected else usual+package.threshold, cutoff_label="Review only above"))
    charts.append(FlowChart("From source orders to later review workload", (
        FlowStage("Order headers",source["orders"],f'{source["unavailable_shipment_date_count"]} missing shipment dates; not assessed'),
        FlowStage("Completed orders",source["completed_orders"],"Across the source history"),
        FlowStage("Later completed orders",report["replay"]["observation_count"],"Held back from learning"),
        FlowStage("Orders marked",report["replay"]["alert_count"],"Worth investigating")),
        "Each order is counted once; missing shipment dates are not treated as late."))
    return ReviewDisplayContext(
        title="Which completed orders took unusually long to ship?",
        purpose="Once a shipment is recorded, identify orders worth investigating because they took unusually long to ship. This does not predict when an open order will ship.",
        item_singular="order", item_plural="orders", charts=tuple(charts),
        quick_summary=ReviewSummary(
            purpose="Find completed orders that took unusually long to ship.",
            finding=finding_text,
            normal=usual_text, example=actual_example,
            action="Check shipment dates and shipping records; record any explanation.",
            limit="Teaching data. A review is not proof of a mistake or missed delivery promise.",
        ),
        normal_explanation=f"REFLEX compares each completed order with {comparison} Typical values are comparisons, not delivery promises.",
        reviewer_action="Check the order date, shipment date and shipping records first. Ask whether there is a legitimate explanation. Record your judgement; no automatic action is taken.",
        caveat="Microsoft Northwind is a historical teaching sample, not real commerce. These scores suggest where to look, not proof of a mistake, missed delivery promise or carrier responsibility. Missing shipment dates are not scored.",
        group_explanation="The optional comparison groups use the recorded shipper ID and whether the order has one or multiple lines. These help compare similar orders, not rank carriers. " + ("The peer candidate was selected." if peer_selected else "One typical time for all orders worked as well on the training comparison."),
        group_investigation="Inspect the underlying examples and recorded dates before drawing conclusions or changing the review budget.",
        technical=TechnicalReviewContext(
            source_explanation=(f"Northwind has {source['orders']} order headers, {source['completed_orders']} recorded shipments and "
                f"{source['unavailable_shipment_date_count']} missing shipment dates. All six discovery CSVs were checked against "
                "the exact pinned source SQL. The discovery header extract lacks ShippedDate, so recover that field only from SQL. "
                "Five declared foreign keys were validated at their actual grains, including Orders.ShipVia to Shippers.ShipperID; "
                "aggregate distinct detail lines to one order rather than multiply header facts. Customer/product/supplier keys verify "
                "integrity; mutable catalog stock, supplier and price fields are not model inputs."),
            split_explanation="Learn only from shipments recorded before the next stage begins. Keep shipments on the same date together. An order may have been placed earlier; "
                "only its completion makes the measured elapsed days available. No later completion contributes to fit, selection or calibration.",
            candidate_labels={"northwind.completed-order-delay@baseline-pooled-v1": "One pooled median",
                              "northwind.completed-order-delay@peer-carrier-size-v1": "Shipper and line-count medians"},
            candidate_comparison="Compare how far each estimate of the usual shipping time was from the actual days on later training orders. "
                "The middle error (median) is less affected by unusually long shipments. Prefer the simpler all-order comparison when results tie. This measures usual-time fit, not whether a review finds a genuine problem.",
            grouping_explanation="The optional groups compare orders with the same recorded shipper and one versus multiple product lines. A shipper ID is a category, not a measured number. "
                "Do not group by the shipping time being scored. Groups need 20 earlier orders; otherwise use the all-order median. "
                "These groups are descriptive, not carrier performance grades.",
            scaling_explanation="No normalization or clustering is needed: every score is measured in excess calendar days. "
                "Line count and carrier ID are candidate grouping context only. They make zero direct contribution to the score.",
            score_explanation="Score = max(0, observed shipment days − the fitted median). Faster shipments cannot raise the score. "
                "All positive score contribution is the duration gap, not a causal explanation or probability." + example,
            cutoff_explanation="Learn the chosen usual time from both training blocks and save it. Use a separate set of later orders to set a cutoff that limits the review workload. "
                "Only an extra delay greater than the cutoff is marked for review; one exactly equal is not. The 5% target describes the calibration review workload, not a guaranteed future rate.",
            limitations="Historical teaching sample only. No independent records of genuine anomalies or actual delivery times. Orders without a shipment date cannot be assessed. "
                "Line and shipper snapshot facts are assumed available by completion, but modification timestamps are absent. "
                "This cannot tell whether an open order is already late, explain the cause or establish that a delivery promise was broken.",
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
