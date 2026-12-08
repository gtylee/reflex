"""One-sided completed shipment comparison; local application-owned lens."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
import math
from pathlib import Path
from statistics import median

from reflex.contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from reflex.core import FittedLensPackage
from reflex.core.models.events import NativeEvent
from reflex.core.models.features import EventWindowFeatures
from reflex.registry import FunctionRegistry, FunctionSpec

from source import EVENT, SOURCE

LENS = "northwind.completed-order-delay"
FEATURES = ("days_to_ship", "line_count", "shipper_id")
FEATURE_METADATA = (
    {"name": "days_to_ship", "label": "Order to shipment", "unit": "calendar days",
     "description": "Elapsed days from recorded order date to recorded shipment date.",
     "source_recipe": "Orders.ShippedDate − Orders.OrderDate at completed-order grain"},
    {"name": "line_count", "label": "Order lines", "unit": "lines",
     "description": "Number of line records for this order; possible peer context only.",
     "source_recipe": "count distinct (OrderID, ProductID) in validated Order Details"},
    {"name": "shipper_id", "label": "Shipper identifier", "unit": "ID",
     "description": "Categorical recorded carrier ID; not a number with arithmetic meaning.",
     "source_recipe": "Orders.ShipVia joined to Shippers.ShipperID by declared foreign key"},
)
MIN_GROUP_ROWS = 20


def feature_row(event: NativeEvent) -> EventWindowFeatures:
    if event.event_type != EVENT or event.source != SOURCE:
        raise ValueError("expected a normalized Northwind completed shipment event")
    attrs = event.attributes
    if set(attrs) != {"order_id", "order_date", "line_count", "shipper_id"}:
        raise ValueError("unexpected completed order attribute schema")
    order_id = attrs["order_id"]
    if (not isinstance(order_id, str) or not order_id.isdecimal()
            or event.entity_ids != (f"Order {order_id}",)
            or event.event_id != f"northwind/order/{order_id}/shipped"):
        raise ValueError("order completion ID and entity must match source header")
    start = datetime.strptime(attrs["order_date"], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    seconds = (event.event_time - start).total_seconds()
    if seconds <= 0 or seconds % 86400:
        raise ValueError("completed order interval must be positive whole calendar days")
    for name in ("line_count", "shipper_id"):
        if type(attrs[name]) is not int or attrs[name] < 1:
            raise ValueError(f"{name} must be a positive integer")
    return EventWindowFeatures(subject=event.entity_ids[0], window_start=start, window_end=event.event_time,
        feature_values={"days_to_ship": seconds/86400, "line_count": float(attrs["line_count"]),
                        "shipper_id": float(attrs["shipper_id"])},
        supporting_event_ids=(event.event_id,), event_count=1, cohort="completed-orders")


def group_key(row):
    # No shipment duration or future label determines peer assignment.
    shipper = int(row.feature_values["shipper_id"])
    size = "one-line" if row.feature_values["line_count"] == 1 else "multi-line"
    return f"shipper-{shipper}/{size}"


def _baseline(values):
    return {"median_days": float(median(values)), "training_rows": len(values)}


class ShipmentDelayCandidate:
    lens_id = LENS
    feature_names = FEATURES
    metric_name = "median_absolute_error_days"
    provider = "examples.reflex-builder.northwind-monitoring"
    provider_version = "1"

    def __init__(self, *, use_peers: bool):
        self.use_peers = use_peers
        # In a selection tie the simpler model wins the core's lexical tiebreak.
        self.version = "peer-carrier-size-v1" if use_peers else "baseline-pooled-v1"

    def fit(self, rows: Sequence[EventWindowFeatures]):
        pooled = _baseline([row.feature_values["days_to_ship"] for row in rows])
        group_values = defaultdict(list)
        for row in rows:
            group_values[group_key(row)].append(row.feature_values["days_to_ship"])
        groups = {key: _baseline(values) for key, values in sorted(group_values.items())}
        supported = [key for key, group in groups.items() if group["training_rows"] >= MIN_GROUP_ROWS]
        return {"pooled": pooled, "groups": groups, "supported_groups": supported if self.use_peers else [],
                "min_group_rows": MIN_GROUP_ROWS, "use_peers": self.use_peers}

    def review_group(self, model, row):
        key = group_key(row)
        return key if key in model["supported_groups"] else "pooled"

    def _reference(self, model, row):
        group = self.review_group(model, row)
        return model["pooled"] if group == "pooled" else model["groups"][group]

    def validation_loss(self, model, rows):
        return median(abs(row.feature_values["days_to_ship"] - self._reference(model, row)["median_days"])
                      for row in rows)

    def score(self, model, rows):
        return [max(0., row.feature_values["days_to_ship"] - self._reference(model, row)["median_days"])
                for row in rows]

    def explain(self, model, row):
        baseline = self._reference(model, row)
        days = row.feature_values["days_to_ship"]
        excess = max(0., days - baseline["median_days"])
        return {"features": dict(row.feature_values), "peer": self.review_group(model, row),
                "expected_days": baseline["median_days"], "excess_days": excess,
                "reference_label": "Historical median shipment days",
                "feature_references": {"days_to_ship": baseline["median_days"]},
                "feature_residuals": {"days_to_ship": days - baseline["median_days"]},
                "feature_contributions": {"days_to_ship": excess, "line_count": 0., "shipper_id": 0.},
                "contribution_semantics": "positive excess calendar days above assigned median; "
                    "line count and shipper are peer context only, not attribution or causal effects",
                "reference_details": {"observations": baseline["training_rows"], "candidate_group": group_key(row),
                                      "pooled_median_days": model["pooled"]["median_days"]}}

    def fit_diagnostics(self, model):
        return {"score_definition": "max(0, observed shipment days − fitted median days)",
                "comparator": "strictly greater than calibration cutoff; ties not flagged",
                "peer_rule": "categorical shipper × one-vs-multiple detail lines; pooled fallback if fewer than 20 fit rows",
                "model_uses_peers": model["use_peers"], "pooled": model["pooled"],
                "training_group_profiles": model["groups"], "supported_groups": model["supported_groups"]}

    def encode(self, model):
        return model

    def decode(self, payload: Mapping):
        if payload["use_peers"] != self.use_peers or payload["min_group_rows"] != MIN_GROUP_ROWS:
            raise ValueError("fitted comparator policy differs from candidate")
        groups = payload["groups"]
        expected = sorted(key for key, value in groups.items() if value["training_rows"] >= MIN_GROUP_ROWS)
        if payload["supported_groups"] != (expected if self.use_peers else []):
            raise ValueError("invalid saved supported peer group set")
        for value in (payload["pooled"], *groups.values()):
            if not math.isfinite(value["median_days"]) or value["median_days"] <= 0 or value["training_rows"] < 1:
                raise ValueError("invalid saved shipment comparator")
        return dict(payload)


CANDIDATES = (ShipmentDelayCandidate(use_peers=False), ShipmentDelayCandidate(use_peers=True))


def observe(event, _state, *, package: FittedLensPackage):
    if event.provenance.get("source_fingerprint") != package.manifest["source_fingerprint"]:
        raise ValueError("completion event does not belong to the approved source fingerprint")
    row = feature_row(event)
    observation = package.score([row])[0]
    derived = observation.as_event()
    value = observation.value
    reason = (f"{row.feature_values['days_to_ship']:g} calendar days to shipment versus "
              f"historical median {value['expected_days']:g}; review cutoff is "
              f"more than {value['threshold']:g} extra days.")
    return [derived.model_copy(update={"event_type": "observation.northwind_shipment_review",
        "payload": {**derived.payload, "reason": reason, "review": value["is_anomaly"],
                    "external_action_enabled": False}})]


def bind(package: FittedLensPackage, registry: FunctionRegistry):
    ref = FunctionRef(function_id=LENS, version=package.version, kind="lens")
    here = Path(__file__).resolve().parent
    code_digests = [sha256((here/name).read_bytes()).hexdigest() for name in ("lens.py", "source.py")]
    digest = sha256((package.manifest["package_sha256"] + "".join(code_digests)).encode()).hexdigest()
    registry.register_many((FunctionSpec(ref, partial(observe, package=package),
        description="Completed order shipment-delay review only", provider="northwind-monitoring",
        provider_version="1", artifact_digest=digest),))
    return ReactionDefinition(reaction_id=LENS, version=package.version, subscriptions=(EVENT,),
        nodes=(ReactionNode(node_id="score", function=ref, accepts_event_types=(EVENT,)),))
