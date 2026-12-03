import csv
import importlib.util
import json
from pathlib import Path
import sqlite3

import pytest

from reflex.cli import main as reflex_main
from reflex.ontology_discovery import (OntologyProposalError, assert_candidate_fresh,
    author_proposal, candidate_record, profile_summary, validate_proposal, _json_object)
from reflex.ontology_sources import materialize_hypothesis, profile_sources


class FakeLuna:
    def __init__(self, proposal):
        self.proposal = proposal
        self.messages = []

    def reply(self, messages):
        self.messages.extend(messages)
        return json.dumps(self.proposal)

    def provider_metadata(self):
        return {"provider": "deterministic-test-double", "model": "none", "calls_used": 1,
                "total_tokens": {"prompt_tokens": 11, "completion_tokens": 7}}


def test_model_json_extraction_handles_fences_without_relaxing_candidate_schema():
    value = _json_object('```json\n{"ontology_id":"x","description":"brace } in string"}\n```')
    assert value == {"ontology_id": "x", "description": "brace } in string"}
    with pytest.raises(OntologyProposalError, match="did not contain"):
        _json_object("no JSON object here")


def _write_trade_sources(folder):
    trade_path = folder / "trades.jsonl"
    party_path = folder / "counterparties.csv"
    with party_path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["counterparty_id", "name", "risk_tier"])
        writer.writerows([[f"CP{i:03d}", f"Party {i}", "high" if i == 1 else "standard"] for i in range(1, 5)])
    from datetime import datetime, timedelta, timezone
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    amounts = [100, 130, 160, 190, 220, 250, 140, 180, 200, 240, 110, 170,
               210, 150, 230, 120, 260, 145, 195, 225, 115, 155, 205, 245,
               135, 175, 215, 255, 125, 185, 950, 120, 760, 135]
    with trade_path.open("w") as stream:
        for index, amount in enumerate(amounts):
            record = {"trade_id": f"T{index:03d}", "counterparty_code": f"CP{index % 4 + 1:03d}",
                "amount_usd": amount, "occurred_at": (start + timedelta(days=index)).isoformat(),
                "side": "buy" if index % 2 == 0 else "sell"}
            stream.write(json.dumps(record) + "\n")
    return trade_path, party_path


def _gold_from_catalog(catalog):
    hypothesis = next(item for item in catalog.relationship_hypotheses
                      if item.hypothesis_id == "rel:trades.counterparty_code->counterparties.counterparty_id")
    return {"ontology_id": "test-trade-ontology", "ontology_version": "1",
        "entities": [
            {"entity_id": "trade", "label": "Trade", "source_table": "trades",
             "table_evidence": "file name and observed trade fields", "fields": {
                "id": {"source_field": "trade_id", "meaning": "Trade identifier", "evidence": "observed source field"},
                "counterparty_key": {"source_field": "counterparty_code", "meaning": "Counterparty reference", "evidence": "measured overlap hypothesis"},
                "amount": {"source_field": "amount_usd", "meaning": "USD amount", "evidence": "unit hint is explicit in field name"},
                "event_time": {"source_field": "occurred_at", "meaning": "Trade timestamp", "evidence": "ISO-8601 parse evidence"},
                "side": {"source_field": "side", "meaning": "Buy or sell direction", "evidence": "categorical source field"}}},
            {"entity_id": "counterparty", "label": "Counterparty", "source_table": "counterparties",
             "table_evidence": "file name and observed counterparty fields", "fields": {
                "id": {"source_field": "counterparty_id", "meaning": "Counterparty key", "evidence": "unique source field"},
                "name": {"source_field": "name", "meaning": "Counterparty name", "evidence": "text field"},
                "risk_tier": {"source_field": "risk_tier", "meaning": "Recorded risk tier", "evidence": "categorical source field"}}}],
        "relationships": [{"relationship_id": "trade-counterparty", "from_entity": "trade",
            "from_semantic_field": "counterparty_key", "to_entity": "counterparty", "to_semantic_field": "id",
            "hypothesis_id": hypothesis.hypothesis_id,
            "meaning": "Trade values overlap the counterparty identifiers in this sample.",
            "evidence": hypothesis.evidence}], "open_questions": []}


def test_csv_jsonl_schema_profile_and_hypotheses_are_deterministic(tmp_path):
    trade_path, party_path = _write_trade_sources(tmp_path)
    first = profile_sources([trade_path, party_path])
    second = profile_sources([party_path, trade_path])
    assert first.catalog.source_fingerprint == second.catalog.source_fingerprint
    trades = next(table for table in first.catalog.tables if table.name == "trades")
    fields = {field.name: field for field in trades.fields}
    assert trades.source_format == "jsonl" and trades.source_rows_seen == 34
    assert fields["amount_usd"].inferred_type == "integer"
    assert fields["amount_usd"].unit_hint == "USD"
    assert fields["occurred_at"].timestamp_parse_count == 34
    assert fields["trade_id"].primary_key_candidate is True
    assert all(h.status == "hypothesis_only" for h in first.catalog.relationship_hypotheses)
    many_to_one = next(h for h in first.catalog.relationship_hypotheses
        if h.hypothesis_id == "rel:trades.counterparty_code->counterparties.counterparty_id")
    one_to_many = next(h for h in first.catalog.relationship_hypotheses
        if h.hypothesis_id == "rel:counterparties.counterparty_id->trades.counterparty_code")
    assert many_to_one.proposed_cardinality == "many-to-one"
    assert one_to_many.proposed_cardinality == "one-to-many"
    assert len(materialize_hypothesis(first, many_to_one.hypothesis_id)) == 34
    prompt_metadata = json.dumps(profile_summary(first.catalog))
    assert str(tmp_path) not in prompt_metadata
    assert "T000" not in prompt_metadata and "CP001" not in prompt_metadata


def test_sqlite_uses_same_catalog_contract_and_preserves_declared_fk(tmp_path):
    path = tmp_path / "small.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE parties (party_id TEXT PRIMARY KEY, label TEXT);
            CREATE TABLE orders (order_id TEXT PRIMARY KEY, party_key TEXT REFERENCES parties(party_id));
            INSERT INTO parties VALUES ('P1','Alpha'),('P2','Beta');
            INSERT INTO orders VALUES ('O1','P1'),('O2','P1'),('O3','P2');
        """)
    bundle = profile_sources([path])
    assert {table.name for table in bundle.catalog.tables} == {"parties", "orders"}
    relation = next(h for h in bundle.catalog.relationship_hypotheses
                    if h.from_table == "orders" and h.to_table == "parties")
    assert relation.proposed_cardinality == "many-to-one"
    assert "declared database foreign key=True" in relation.evidence
    reverse = next(h for h in bundle.catalog.relationship_hypotheses
                   if h.from_table == "parties" and h.to_table == "orders")
    assert reverse.proposed_cardinality == "one-to-many"


def test_pascal_case_identifier_names_produce_relationship_hypotheses(tmp_path):
    orders = tmp_path / "orders.csv"
    parties = tmp_path / "parties.csv"
    orders.write_text("OrderID,CustomerID\n1,A\n2,A\n3,B\n", encoding="utf-8")
    parties.write_text("CustomerID\nA\nB\n", encoding="utf-8")
    bundle = profile_sources([orders, parties])
    relation = next(item for item in bundle.catalog.relationship_hypotheses
                    if item.hypothesis_id == "rel:orders.CustomerID->parties.CustomerID")
    assert relation.proposed_cardinality == "many-to-one"
    assert relation.source_match_rate == 1.0


def test_differently_named_identifier_overlap_surfaces_numeric_false_candidates(tmp_path):
    orders = tmp_path / "orders.csv"
    orders.write_text("ShipVia\n1\n2\n3\n1\n2\n", encoding="utf-8")
    paths = [orders]
    for table, field in (("shippers", "ShipperID"), ("products", "ProductID"),
                         ("suppliers", "SupplierID")):
        path = tmp_path / f"{table}.csv"
        path.write_text(f"{field}\n1\n2\n3\n", encoding="utf-8")
        paths.append(path)
    bundle = profile_sources(paths)
    candidates = [h for h in bundle.catalog.relationship_hypotheses
        if h.from_table == "orders" and h.from_field == "ShipVia"
        and h.proposed_cardinality == "many-to-one"]
    actual = {h.to_table: h.to_field for h in candidates}
    # Independent schema gold says only the Shippers match is a declared link;
    # numeric overlap also creates two false candidates with perfect coverage.
    gold = {("shippers", "ShipperID")}
    predicted = {(h.to_table, h.to_field) for h in candidates}
    precision = len(predicted & gold) / len(predicted)
    recall = len(predicted & gold) / len(gold)
    assert actual == {"products": "ProductID", "shippers": "ShipperID", "suppliers": "SupplierID"}
    assert precision == pytest.approx(1 / 3)
    assert recall == 1.0
    assert all(h.source_match_rate == 1.0 and h.target_unique_rate == 1.0 for h in candidates)
    assert all(h.type_compatibility == "identifier_representation" for h in candidates)


def test_northwind_post_authoring_evaluator_reports_precision_recall(tmp_path):
    evaluator_path = (Path(__file__).parents[1]
        / "examples/reflex-builder/northwind-discovery/evaluate_relationship_candidates.py")
    spec = importlib.util.spec_from_file_location("northwind_candidate_evaluator", evaluator_path)
    assert spec and spec.loader
    evaluator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(evaluator)
    orders = tmp_path / "orders.csv"
    orders.write_text("ShipVia,CustomerID\n1,C1\n2,C2\n3,C3\n1,C1\n2,C2\n", encoding="utf-8")
    customers = tmp_path / "customers.csv"
    customers.write_text("CustomerID\nC1\nC2\nC3\n", encoding="utf-8")
    sources = [orders, customers]
    for table, field in (("shippers", "ShipperID"), ("products", "ProductID"),
                         ("suppliers", "SupplierID")):
        path = tmp_path / f"{table}.csv"
        path.write_text(f"{field}\n1\n2\n3\n", encoding="utf-8")
        sources.append(path)
    result = evaluator.evaluate([str(path) for path in sources])
    assert result["candidate_count"] == 4
    assert result["true_positive_count"] == 2
    assert result["false_positive_count"] == 2
    assert result["precision"] == pytest.approx(1 / 2)
    assert result["recall"] == 1.0
    assert result["all_relationships_remain_hypotheses"] is True


def test_derived_measure_is_separate_from_physical_source_fields(tmp_path):
    from reflex.ontology_discovery import OntologyProposal
    path = tmp_path / "order_details.csv"
    path.write_text("UnitPrice,Quantity,Discount\n10,2,0.1\n", encoding="utf-8")
    catalog = profile_sources([path]).catalog
    proposal = OntologyProposal.model_validate({
        "ontology_id": "northwind-test", "ontology_version": "1",
        "entities": [{"entity_id": "order_line", "label": "Order line",
            "source_table": "order_details", "table_evidence": "Source row records line data.",
            "fields": {
                "unit_price": {"source_field": "UnitPrice", "meaning": "Recorded unit price", "evidence": "Physical source column."},
                "quantity": {"source_field": "Quantity", "meaning": "Recorded item quantity", "evidence": "Physical source column."},
                "discount": {"source_field": "Discount", "meaning": "Recorded discount ratio", "evidence": "Physical source column."}}}],
        "derived_measures": [{"measure_id": "extended_line_price", "entity_id": "order_line",
            "label": "Extended line price", "source_fields": ["UnitPrice", "Quantity", "Discount"],
            "formula_description": "UnitPrice times Quantity times one minus Discount.",
            "evidence": "Documented by the source sample's extended-price view."}],
        "relationships": [], "open_questions": []})
    validate_proposal(proposal, catalog)
    assert proposal.derived_measures[0].source_fields == ("UnitPrice", "Quantity", "Discount")
    invalid = proposal.model_dump(mode="json")
    invalid["entities"][0]["fields"]["extended_line_price"] = {
        "source_field": "line_value", "meaning": "Calculated line amount", "evidence": "derived"}
    invalid["derived_measures"] = []
    with pytest.raises(OntologyProposalError, match="unknown source field"):
        validate_proposal(OntologyProposal.model_validate(invalid), catalog)


def test_numeric_taxonomy_codes_are_categorical_and_numeric_ids_are_strings(tmp_path):
    path = tmp_path / "codes.csv"
    path.write_text("event_code,quad_class,global_event_id,amount_usd\n01,2,123,5.5\n040,1,124,7.5\n")
    table = profile_sources([path]).catalog.tables[0]
    fields = {field.name: field for field in table.fields}
    assert fields["event_code"].inferred_type == "categorical"
    assert fields["quad_class"].inferred_type == "categorical"
    assert fields["global_event_id"].inferred_type == "string"
    assert fields["amount_usd"].inferred_type == "number"


def test_json_array_adapter_profiles_typed_fields_and_nulls(tmp_path):
    source = tmp_path / "inventory.json"
    source.write_text(json.dumps([
        {"record_id": "A1", "elapsed_ms": 125, "occurred_at": "2026-04-01T10:00:00Z", "memo": None},
        {"record_id": "A2", "elapsed_ms": 250, "occurred_at": "2026-04-01T10:01:00Z", "memo": "ok"},
    ]))
    bundle = profile_sources([source])
    table = bundle.catalog.tables[0]
    fields = {field.name: field for field in table.fields}
    assert table.source_format == "json"
    assert table.source_rows_seen == 2
    assert fields["memo"].null_count == 1
    assert fields["elapsed_ms"].unit_hint == "milliseconds"
    assert fields["occurred_at"].timestamp_format_evidence == ("ISO-8601",)


def test_luna_proposal_requires_exact_fields_and_measured_join(tmp_path):
    trade, parties = _write_trade_sources(tmp_path)
    bundle = profile_sources([trade, parties])
    gold = _gold_from_catalog(bundle.catalog)
    fake = FakeLuna(gold)
    proposal, usage = author_proposal(bundle.catalog, goal="Review unusually large trade amounts.", model=fake)
    assert usage["total_tokens"] == {"prompt_tokens": 11, "completion_tokens": 7}
    assert "T000" not in fake.messages[0]["content"]
    assert str(tmp_path) not in fake.messages[0]["content"]
    assert validate_proposal(proposal, bundle.catalog)["trade-counterparty"] == "many-to-one"
    focus = ("trades.trade_id", "trades.counterparty_code", "trades.amount_usd", "trades.occurred_at",
             "counterparties.counterparty_id", "counterparties.name", "counterparties.risk_tier")
    focused = profile_summary(bundle.catalog, focus_fields=focus)
    assert {field["name"] for table in focused["tables"] for field in table["fields"]} == {
        "trade_id", "counterparty_code", "amount_usd", "occurred_at", "counterparty_id", "name", "risk_tier"}
    with pytest.raises(OntologyProposalError, match="outside the authoring focus"):
        author_proposal(bundle.catalog, goal="Review unusually large trade amounts.",
            focus_fields=focus[:-1], model=FakeLuna(gold))
    invalid = json.loads(json.dumps(gold))
    invalid["relationships"][0]["hypothesis_id"] = "guessed-join"
    with pytest.raises(OntologyProposalError, match="no measured overlap"):
        invalid_proposal, _ = author_proposal(bundle.catalog, goal="Review unusually large trade amounts.",
                                              model=FakeLuna(invalid))


def test_actual_reflex_cli_prepare_approve_and_score_without_runtime_model_calls(tmp_path, monkeypatch, capsys):
    import reflex.ontology_cli as ontology_cli
    trade, parties = _write_trade_sources(tmp_path)
    bundle = profile_sources([trade, parties])
    gold = _gold_from_catalog(bundle.catalog)
    reference_path = tmp_path / "gold.json"
    reference_path.write_text(json.dumps(gold))
    provider = FakeLuna(gold)
    monkeypatch.setattr(ontology_cli, "CodexCliChat", lambda **_kwargs: provider)
    workspace = tmp_path / "run"
    assert reflex_main(["ontology", "prepare", "--source", str(trade), "--source", str(parties),
        "--goal", "Review unusually large trade amounts with counterparty context.",
        "--workspace", str(workspace), "--reference", str(reference_path),
        "--signal-entity", "trade", "--signal-semantic", "amount", "--time-semantic", "event_time"]) == 0
    prepare_report = json.loads(capsys.readouterr().out)
    assert prepare_report["status"] == "staged"
    assert prepare_report["comparison"]["semantic_field_and_table_mapping_exact"] is True
    assert prepare_report["comparison"]["relationship_and_cardinality_exact"] is True
    assert prepare_report["comparison"]["holdout_reaction_decisions_exact"] is True
    assert prepare_report["comparison"]["candidate_holdout_flags"] == 2
    with pytest.raises(SystemExit) as blocked:
        reflex_main(["ontology", "score", "--workspace", str(workspace)])
    assert blocked.value.code == 2
    capsys.readouterr()
    assert reflex_main(["ontology", "approve", "--workspace", str(workspace)]) == 0
    capsys.readouterr()
    assert reflex_main(["ontology", "score", "--workspace", str(workspace)]) == 0
    score_report = json.loads(capsys.readouterr().out)
    assert score_report["holdout_events_scored"] == 9
    assert score_report["review_flags"] == 2
    assert score_report["runtime_llm_calls"] == 0
    assert score_report["external_actions"] is False
    assert (workspace / "evidence.duckdb").is_file()
    changed = json.loads(trade.read_text().splitlines()[0])
    changed["amount_usd"] += 1
    trade.write_text(json.dumps(changed) + "\n" + "\n".join(trade.read_text().splitlines()[1:]) + "\n")
    with pytest.raises(OntologyProposalError, match="source files or schema changed"):
        assert_candidate_fresh(json.loads((workspace / "candidate.json").read_text()), profile_sources([trade, parties]).catalog)


def test_reflex_cli_selects_optional_openai_provider_and_model(tmp_path, monkeypatch, capsys):
    import reflex.ontology_cli as ontology_cli
    trade, parties = _write_trade_sources(tmp_path)
    gold = _gold_from_catalog(profile_sources([trade, parties]).catalog)
    selected = {}

    def provider_factory(**kwargs):
        selected.update(kwargs)
        return FakeLuna(gold)

    monkeypatch.setattr(ontology_cli, "OpenAIResponsesChat", provider_factory)
    workspace = tmp_path / "openai-run"
    assert reflex_main(["ontology", "prepare", "--source", str(trade), "--source", str(parties),
        "--goal", "Review unusually large trade amounts with counterparty context.",
        "--workspace", str(workspace), "--signal-entity", "trade", "--provider", "openai",
        "--model", "test-openai-model"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert selected == {"model": "test-openai-model", "max_calls": 1, "timeout": 90}
    assert report["provider_metadata"]["provider"] == "deterministic-test-double"


def test_schema_interpretation_does_not_require_a_join_or_detector(tmp_path, monkeypatch, capsys):
    import reflex.ontology_cli as ontology_cli
    trade, parties = _write_trade_sources(tmp_path)
    bundle = profile_sources([trade, parties])
    proposal = _gold_from_catalog(bundle.catalog)
    proposal["relationships"] = []
    focus_path = tmp_path / "focus-fields.txt"
    focus_path.write_text("\n".join(f"{entity['source_table']}.{item['source_field']}"
        for entity in proposal["entities"] for item in entity["fields"].values()) + "\n")
    provider = FakeLuna(proposal)
    monkeypatch.setattr(ontology_cli, "CodexCliChat", lambda **_kwargs: provider)
    workspace = tmp_path / "interpretation"
    assert reflex_main(["ontology", "interpret", "--source", str(trade), "--source", str(parties),
        "--goal", "Explain the source tables and their documented fields.", "--workspace", str(workspace),
        "--source-context", "The documented join is only a measured hypothesis.",
        "--focus-fields-file", str(focus_path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "awaiting_semantic_review"
    assert report["semantic_proposal"]["relationships"] == []
    assert report["external_actions"] is False
    prompt = provider.messages[0]["content"]
    assert "The documented join is only a measured hypothesis." in prompt
    assert "T000" not in prompt and str(tmp_path) not in prompt
    saved = json.loads((workspace / "interpretation-candidate.json").read_text())
    assert saved["interpretation_only"] is True
    assert len(saved["authoring_focus_fields"]) == 8
