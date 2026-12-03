"""Compare Northwind relationship hypotheses with the pinned SQL FK list.

Run this evaluator only after ontology authoring: its independent documented
foreign-key reference is benchmark truth and must not be sent to Luna.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from reflex.ontology_sources import profile_sources


SOURCE_COMMIT = "2f85f3724ee45776a5183ed34d064488a6e1dc53"
# Transcribed independently from the FK declarations in Microsoft's pinned
# instnwnd.sql; deliberately kept out of the authoring context and prompt.
DOCUMENTED_LINKS = {
    ("orders", "CustomerID", "customers", "CustomerID"),
    ("orders", "ShipVia", "shippers", "ShipperID"),
    ("order_details", "OrderID", "orders", "OrderID"),
    ("order_details", "ProductID", "products", "ProductID"),
    ("products", "SupplierID", "suppliers", "SupplierID"),
}


def evaluate(sources: list[str]) -> dict:
    bundle = profile_sources(sources, sample_limit=100_000)
    available_fields = {(table.name, field.name) for table in bundle.catalog.tables for field in table.fields}
    gold = {link for link in DOCUMENTED_LINKS
            if (link[0], link[1]) in available_fields and (link[2], link[3]) in available_fields}
    # Count child-to-parent edges once. Reverse one-to-many views are useful
    # for exploration but duplicate the same underlying relation in precision.
    hypotheses = [item for item in bundle.catalog.relationship_hypotheses
                  if item.proposed_cardinality == "many-to-one"]
    predicted = {(item.from_table, item.from_field, item.to_table, item.to_field)
                 for item in hypotheses}
    true_positive = predicted & gold
    false_positive = predicted - gold
    false_negative = gold - predicted
    precision = len(true_positive) / len(predicted) if predicted else 0.0
    recall = len(true_positive) / len(gold) if gold else 0.0
    named = {(item.from_table, item.from_field, item.to_table, item.to_field)
             for item in hypotheses if item.name_similarity}
    named_tp = len(named & gold)
    return {
        "reference": f"Microsoft SQL Server samples instnwnd.sql at {SOURCE_COMMIT}",
        "source_fingerprint": bundle.catalog.source_fingerprint,
        "candidate_direction": "many-to-one child-to-parent hypotheses only",
        "gold_link_count": len(gold),
        "candidate_count": len(predicted),
        "true_positive_count": len(true_positive),
        "false_positive_count": len(false_positive),
        "false_negative_count": len(false_negative),
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "same_name_baseline": {
            "candidate_count": len(named),
            "true_positive_count": named_tp,
            "false_positive_count": len(named) - named_tp,
            "false_negative_count": len(gold) - named_tp,
            "precision": round(named_tp / len(named), 6) if named else 0.0,
            "recall": round(named_tp / len(gold), 6) if gold else 0.0,
        },
        "candidates": [{
            "hypothesis_id": item.hypothesis_id,
            "from": f"{item.from_table}.{item.from_field}",
            "to": f"{item.to_table}.{item.to_field}",
            "name_similarity": item.name_similarity,
            "type_compatibility": item.type_compatibility,
            "source_match_rate": item.source_match_rate,
            "target_match_rate": item.target_match_rate,
            "target_unique_rate": item.target_unique_rate,
            "documented_fk_match": (item.from_table, item.from_field, item.to_table, item.to_field) in gold,
        } for item in hypotheses],
        "false_negatives": [list(link) for link in sorted(false_negative)],
        "all_relationships_remain_hypotheses": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", action="append", required=True, help="minimized local table file; repeat per table")
    parser.add_argument("--output", type=Path, help="optional JSON output path")
    args = parser.parse_args()
    result = evaluate(args.source)
    encoded = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)


if __name__ == "__main__":
    main()
