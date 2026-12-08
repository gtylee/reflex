"""Compare alternative typical-time estimates without altering the approved lens.

The additional comparisons are retrospective diagnostics on the existing
training and selection blocks only. Neither calibration nor held-back orders
can select or modify the package. A better usual-time estimator would need
its own proposed version and replay before serving.
"""
from collections import defaultdict
from statistics import mean, median

from lens import MIN_GROUP_ROWS, group_key


def _days(row):
    return row.feature_values["days_to_ship"]


def _shipper(row):
    return f"Shipper {int(row.feature_values['shipper_id'])}"


def _size(row):
    return "One line" if row.feature_values["line_count"] == 1 else "Multiple lines"


def compare_typical_times(fit, selection):
    """Report errors on the same later-training cases for each alternative."""
    if not fit or not selection or max(r.window_end for r in fit) >= min(r.window_end for r in selection):
        raise ValueError("fit must finish before every selection completion")
    pooled = median(_days(row) for row in fit)
    definitions = (
        ("pooled", "One typical time for every order",
         "Ask if all completed orders can share the same historical median.", lambda row: "All orders", True),
        ("shipper-size", "Separate shipper and order-size groups",
         "Ask if the same shipper and similar line count make a better comparison.", group_key, True),
        ("shipper", "Separate shippers",
         "Ask if different recorded shippers have different usual shipment times.", _shipper, False),
        ("size", "One line versus multiple lines",
         "Ask if the number of distinct product lines on the order changes the usual shipment time.", _size, False),
        ("quarter", "Order quarter",
         "Check whether the calendar quarter when an order was placed affects the usual time.",
         lambda row: f"Quarter {(row.window_start.month-1)//3+1}", False),
        ("month", "Order month",
         "Check a finer calendar grouping; a single year of fit does not establish repeatable seasonality.",
         lambda row: row.window_start.strftime("%b"), False),
    )
    results = []
    for key, name, rationale, group, original in definitions:
        values = defaultdict(list)
        for row in fit:
            values[group(row)].append(_days(row))
        supported = {label: median(days) for label, days in values.items() if len(days) >= MIN_GROUP_ROWS}
        errors = [abs(_days(row)-supported.get(group(row), pooled)) for row in selection]
        results.append({
            "id": key, "name": name, "rationale": rationale,
            "participated_in_frozen_selection": original,
            "fit_group_sizes": {label: len(days) for label, days in sorted(values.items())},
            "supported_group_count": len(supported),
            "selection_fallback_count": sum(group(row) not in supported for row in selection),
            "median_absolute_error_days": median(errors), "mean_absolute_error_days": mean(errors),
        })
    return {
        "purpose": "Check ordinary-time estimate quality, not anomaly detection accuracy.",
        "fit_rows": len(fit), "selection_rows": len(selection), "minimum_fit_group_rows": MIN_GROUP_ROWS,
        "results": results,
        "selection_boundary": "Only original pooled and shipper/size candidates selected the frozen package; four extra checks are diagnostic and not activated.",
        "clustering_decision": "Not tested: the target is one elapsed-time quantity. Grouping by elapsed time itself would make slow orders their own peers, defeating the question. Shipper identifiers are categories, not numerical distances. A mixture or other unsupervised algorithm would need a clear additional comparison goal, defensible features, enough repeated observations and usefulness evidence.",
        "seasonality_limit": "The fitting period contains approximately one year of recorded completion dates. Calendar comparisons are exploratory and cannot establish recurring seasonal effects.",
        "evaluation_limit": "Absolute prediction error measures closeness to the usual shipping duration, not whether a review found a genuine problem. No independent anomaly labels exist.",
    }
