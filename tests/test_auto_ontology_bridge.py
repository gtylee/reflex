import json

import pytest

from reflex import auto_ontology_bridge as bridge
from reflex.auto_ontology_bridge import (
    AuthoredConcept, AuthoredRelationship, FieldEvidence, LunaOntology,
    OntologyBindingError, approve, prepare, score,
)


pytest.importorskip("auto_ontology", reason="optional NVIDIA Auto Ontology checkout is not installed")
import pandas as pd


def test_pinned_auto_ontology_metadata_to_approved_reflex_reaction(tmp_path, monkeypatch):
    class FakeLuna:
        def __init__(self, **_kwargs):
            self.calls = [{"status": "succeeded", "token_usage": {"prompt_tokens": 80, "completion_tokens": 90}}]

        def reply(self, _messages):
            return json.dumps({
                "ontology_id": "synthetic-payment-review", "version": "1",
                "origin": "Codex Luna-authored from extracted metadata",
                "description": "Synthetic payment exception review",
                "concepts": [
                    {"concept_id": "payment", "label": "Payment", "table": "payments",
                        "table_evidence": "tables: payments",
                        "fields": {"id": "payment_id", "amount": "amount", "status": "status",
                                   "account_key": "account_id", "event_time": "created_at"},
                        "field_evidence": {key: {"table": "payments", "column": value,
                            "evidence": f"columns: payments.{value}"} for key, value in {
                                "id": "payment_id", "amount": "amount", "status": "status",
                                "account_key": "account_id", "event_time": "created_at"}.items()}},
                    {"concept_id": "account", "label": "Account", "table": "accounts",
                        "table_evidence": "tables: accounts",
                        "fields": {"id": "account_id", "risk_tier": "risk_tier"},
                        "field_evidence": {key: {"table": "accounts", "column": value,
                            "evidence": f"columns: accounts.{value}"} for key, value in {
                                "id": "account_id", "risk_tier": "risk_tier"}.items()}},
                ],
                "relationships": [{"id": "payment-account", "from_concept": "payment",
                    "from_field": "account_key", "to_concept": "account", "to_field": "id",
                    "meaning": "Each payment belongs to an account.", "cardinality": "many-to-one",
                    "evidence": "foreign_keys: payments.account_id accounts.account_id"}],
                "review_goal": "Find unusually large payments for human review.", "ambiguities": [],
            })

        def provider_metadata(self):
            return {"provider": "deterministic test double", "calls_used": 1,
                    "total_tokens": {"prompt_tokens": 80, "completion_tokens": 90}}

    monkeypatch.setattr(bridge, "CodexCliChat", FakeLuna)
    candidate = prepare(tmp_path)
    assert candidate["status"] == "staged"
    assert candidate["auto_ontology"]["version"] == "1.3.0"
    assert candidate["auto_ontology"]["catalog_tables"] == 2
    assert candidate["auto_ontology"]["catalog_columns"] == 7
    assert candidate["auto_ontology"]["source_foreign_keys"] == 1
    assert candidate["stale_ontology_change_rejected"] is True
    assert "Codex Luna-authored" in candidate["ontology_origin"]
    assert candidate["authoring_provider"]["calls_used"] == 1
    assert candidate["manual_reference_comparison"]["generated_sql_exact_match"] is True
    assert candidate["manual_reference_comparison"]["holdout_reaction_decisions_exact_match"] is True
    with pytest.raises(PermissionError, match="separately approved"):
        score(tmp_path)

    approval = approve(tmp_path)
    assert approval["status"] == "approved"
    report = score(tmp_path)
    assert report["holdout_events_scored"] == 8
    assert report["review_flags"] == 3
    assert report["llm_calls"] == 0
    assert report["external_actions"] is False
    assert all(row["reaction_run_id"] and row["observation_id"] for row in report["results"])

    ontology_path = tmp_path / "luna-ontology.json"
    changed = json.loads(ontology_path.read_text())
    changed["version"] = "2"
    ontology_path.write_text(json.dumps(changed))
    with pytest.raises(OntologyBindingError, match="ontology digest changed"):
        score(tmp_path)


def test_independent_customer_orders_gold_accepts_one_to_many_and_rejects_ambiguous_join():
    catalog = {
        "tables": pd.DataFrame([
            {"table_schema": "main", "table_name": "customers"},
            {"table_schema": "main", "table_name": "orders"},
        ]),
        "columns": pd.DataFrame([
            {"table_name": "customers", "column_name": "customer_id"},
            {"table_name": "orders", "column_name": "order_id"},
            {"table_name": "orders", "column_name": "customer_id"},
        ]),
        "pks": pd.DataFrame([
            {"table_name": "customers", "column_name": "customer_id"},
            {"table_name": "orders", "column_name": "order_id"},
        ]),
        "fks": pd.DataFrame([{
            "table_name": "orders", "column_name": "customer_id",
            "referenced_table": "customers", "referenced_column": "customer_id",
        }]),
    }
    gold = LunaOntology(
        ontology_id="independent-customer-orders-gold", version="1",
        origin="Codex Luna-authored from extracted metadata", description="Independent relationship check",
        concepts=(
            AuthoredConcept(concept_id="customer", label="Customer", table="customers",
                table_evidence="tables customers", fields={"id": "customer_id"},
                field_evidence={"id": FieldEvidence(table="customers", column="customer_id",
                    evidence="columns customers.customer_id")}),
            AuthoredConcept(concept_id="order", label="Order", table="orders",
                table_evidence="tables orders", fields={"id": "order_id", "customer_key": "customer_id"},
                field_evidence={"id": FieldEvidence(table="orders", column="order_id", evidence="columns orders.order_id"),
                    "customer_key": FieldEvidence(table="orders", column="customer_id", evidence="columns orders.customer_id")}),
        ),
        relationships=(AuthoredRelationship(id="customer-orders", from_concept="customer", from_field="id",
            to_concept="order", to_field="customer_key", meaning="A customer can have many orders.",
            cardinality="one-to-many", evidence="orders.customer_id references customers.customer_id"),),
        review_goal="Identify orders belonging to each customer.", ambiguities=(),
    )
    bridge._validate_authored_evidence(gold, catalog)
    reference = bridge._read_manual_reference()
    reverse_payment_account = reference.relationships[0].model_copy(update={
        "from_concept": "account", "from_field": "id", "to_concept": "payment",
        "to_field": "account_key",
    })
    reversed_mapping = reference.model_copy(update={"relationships": (reverse_payment_account,)})
    assert bridge._mapped_query(reversed_mapping) == bridge._mapped_query(reference)
    with pytest.raises(OntologyBindingError, match="conflicts with source keys"):
        bridge._validate_authored_evidence(gold.model_copy(update={"relationships": (
            gold.relationships[0].model_copy(update={"cardinality": "many-to-many"}),)}), catalog)
    without_foreign_key = {**catalog, "fks": catalog["fks"].iloc[0:0]}
    with pytest.raises(OntologyBindingError, match="not supported by an extracted foreign key"):
        bridge._validate_authored_evidence(gold, without_foreign_key)


def test_luna_reported_ambiguity_stops_before_staging(monkeypatch):
    class AmbiguousLuna:
        def __init__(self, **_kwargs):
            self.calls = [{"status": "succeeded"}]

        def reply(self, _messages):
            return json.dumps({"ontology_id": "ambiguous", "version": "1",
                "origin": "Codex Luna-authored from extracted metadata", "description": "unclear join",
                "concepts": [], "relationships": [], "review_goal": "review records",
                "ambiguities": ["two tables share a name-like column but there is no foreign key"]})

        def provider_metadata(self):
            return {"provider": "deterministic test double", "calls_used": 1}

    monkeypatch.setattr(bridge, "CodexCliChat", AmbiguousLuna)
    catalog = {"database_name": "ambiguous", "tables": pd.DataFrame(), "columns": pd.DataFrame(),
               "pks": pd.DataFrame(), "fks": pd.DataFrame()}
    with pytest.raises(OntologyBindingError, match="clarify before staging"):
        bridge._author_ontology_with_luna(catalog, "Review records safely")
