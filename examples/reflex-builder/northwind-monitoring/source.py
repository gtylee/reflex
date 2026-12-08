"""Pinned Northwind sample: validate relational grain, release completed-order facts."""
from __future__ import annotations

from collections import defaultdict
import csv
from datetime import datetime, timezone
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

from reflex.core.models.events import NativeEvent

PINNED_SQL_SHA256 = "3cc62b3fca6d244a47dbde698b809331e4f85988a0685b2b370717d431e94871"
SOURCE = "northwind.microsoft-sql-sample"
EVENT = "northwind.order.shipped"

# These aren't inferred via numeric coincidence: each edge is a named FK in
# the exact pinned SQL. Validate uniqueness and complete inclusion as well.
RELATIONSHIPS = (
    ("Orders", "CustomerID", "Customers", "CustomerID", "FK_Orders_Customers"),
    ("Orders", "ShipVia", "Shippers", "ShipperID", "FK_Orders_Shippers"),
    ("Order Details", "OrderID", "Orders", "OrderID", "FK_Order_Details_Orders"),
    ("Order Details", "ProductID", "Products", "ProductID", "FK_Order_Details_Products"),
    ("Products", "SupplierID", "Suppliers", "SupplierID", "FK_Products_Suppliers"),
)


def _discovery_extractor():
    path = Path(__file__).resolve().parent.parent/"northwind-discovery/prepare_sample.py"
    spec = importlib.util.spec_from_file_location("northwind_discovery_extractor", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _date(value: str) -> datetime:
    # The source has date-level precision only; UTC midnight is an explicit
    # convention for chronological ordering, not an inferred shipment time.
    return datetime.strptime(value, "%m/%d/%Y").replace(tzinfo=timezone.utc)


def _keys(rows, fields):
    keys = [tuple(row[field] for field in fields) for row in rows]
    if any(not all(key) for key in keys) or len(set(keys)) != len(keys):
        raise ValueError(f"missing or duplicate declared key {fields}")
    return set(keys)


def load_completed_orders(data: Path, sql: Path):
    """Return normalized shipped orders + audited source/relationship receipt.

    Discovery's allowlisted orders.csv omits ShippedDate; recover it from the
    exact pinned Microsoft sample. No contact/address fields are emitted.
    """
    sql_bytes = sql.read_bytes()
    if sha256(sql_bytes).hexdigest() != PINNED_SQL_SHA256:
        raise ValueError("Northwind SQL must match the pinned source digest")
    sql_text = sql_bytes.decode("utf-8", errors="replace")
    extractor = _discovery_extractor()
    extracted = defaultdict(list)
    shipment_dates = {}
    # Reuse the discovery parser; retain only the existing six-table allowlist
    # and the omitted shipment date. Never store full rows or raw SQL strings.
    for table, row in extractor._inserts(sql_text, extractor._columns(sql_text)):
        fields = extractor.TABLES[table]
        extracted[table].append({field: row[field] for field in fields})
        if table == "Orders":
            if row["OrderID"] in shipment_dates:
                raise ValueError("duplicate SQL order shipment row")
            shipment_dates[row["OrderID"]] = row["ShippedDate"]
    tables, hashes = {}, {"instnwnd.sql": PINNED_SQL_SHA256}
    for table, fields in extractor.TABLES.items():
        path = data/f"{table.lower().replace(' ', '_')}.csv"
        raw = path.read_bytes()
        hashes[path.name] = sha256(raw).hexdigest()
        with path.open(newline="", encoding="utf-8") as stream:
            reader = csv.DictReader(stream)
            if tuple(reader.fieldnames or ()) != fields:
                raise ValueError(f"{table}: discovery extract schema differs from pinned allowlist")
            rows = list(reader)
        if rows != extracted[table]:
            raise ValueError(f"{table}: discovery extract differs from pinned SQL rows")
        tables[table] = rows
    fingerprint = _digest(hashes)
    for table, fields in (("Customers", ("CustomerID",)), ("Orders", ("OrderID",)),
                          ("Order Details", ("OrderID", "ProductID")),
                          ("Products", ("ProductID",)), ("Suppliers", ("SupplierID",)),
                          ("Shippers", ("ShipperID",))):
        _keys(tables[table], fields)
    relationships = []
    for child, fk, parent, pk, constraint in RELATIONSHIPS:
        if f'CONSTRAINT "{constraint}" FOREIGN KEY' not in sql_text:
            raise ValueError(f"missing pinned FK declaration: {constraint}")
        target_keys = {row[pk] for row in tables[parent]}
        references = [row[fk] for row in tables[child]]
        if not all(key in target_keys for key in references):
            raise ValueError(f"unmatched {child}.{fk} values")
        relationships.append({"source": f"{child}.{fk}", "target": f"{parent}.{pk}",
            "source_rows": len(references), "matched_rows": len(references),
            "distinct_source_keys": len(set(references)), "unique_target_keys": len(target_keys),
            "cardinality": "many-to-one", "evidence": constraint})
    lines = defaultdict(list)
    for row in tables["Order Details"]:
        lines[row["OrderID"]].append(row["ProductID"])
    events, unavailable = [], []
    for row in tables["Orders"]:
        order_id = row["OrderID"]
        if not lines[order_id]:
            raise ValueError(f"order {order_id} has no detail lines")
        if not shipment_dates[order_id]:
            unavailable.append(order_id)
            continue
        order_date, shipped_date = _date(row["OrderDate"]), _date(shipment_dates[order_id])
        if shipped_date <= order_date:
            raise ValueError(f"order {order_id} has a nonpositive completion interval")
        events.append(NativeEvent(
            event_id=f"northwind/order/{order_id}/shipped", event_type=EVENT,
            event_time=shipped_date, entity_ids=(f"Order {order_id}",), source=SOURCE,
            attributes={"order_id": order_id, "order_date": order_date.date().isoformat(),
                        "line_count": len(lines[order_id]), "shipper_id": int(row["ShipVia"])},
            provenance={"source_fingerprint": fingerprint,
                "order_header": f"orders.csv#OrderID={order_id}",
                "shipment_date": f"instnwnd.sql#Orders.OrderID={order_id}.ShippedDate",
                "order_line_keys": [f"order_details.csv#OrderID={order_id},ProductID={p}"
                                    for p in sorted(lines[order_id], key=int)],
                "shipper": f"shippers.csv#ShipperID={row['ShipVia']}"}))
    events.sort(key=lambda event: (event.event_time, event.event_id))
    receipt = {"source_identity": SOURCE, "source_fingerprint": fingerprint,
               "source_sha256": hashes, "table_rows": {key: len(rows) for key, rows in tables.items()},
               "relationships": relationships, "orders": len(tables["Orders"]),
               "completed_orders": len(events), "unavailable_shipment_date_count": len(unavailable),
               "unavailable_order_ids": unavailable,
               "mapping": {"grain": "one completed order header; lines aggregate by composite order/product key",
                   "completion_time": "Orders.ShippedDate, recovered from exact pinned source SQL",
                   "days_to_ship": "calendar days from Orders.OrderDate to Orders.ShippedDate",
                   "line_count": "count distinct Order Details.ProductID for this OrderID after FK validation",
                   "shipper_id": "Orders.ShipVia references Shippers.ShipperID (categorical ID only)",
                   "other_joins": "validate customer/product/supplier integrity only; no mutable catalog facts used",
                   "score_time": "when shipment has been recorded, never order creation or delivery",
                   "date_precision": "dates ordered at UTC midnight; no intraday timing is available",
                   "missing_shipment": "abstain, do not infer completion or lateness"},
               "semantic_mapping": "explicit application mapping from declared source foreign keys; no model-authored ontology or human-pilot approval"}
    return tuple(events), receipt
