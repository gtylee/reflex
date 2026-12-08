"""Exercise the BPI workflow contract with a tiny, labelled synthetic trace fixture."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
import json

from reflex.core import build_lens_package
from reflex.core.models.events import Event
from reflex.review import build_lens_review_report
from reflex.review_workflow import render_workflow
from reflex.review_html import render_lens_review_html


def _example_imports(monkeypatch):
    path = Path(__file__).resolve().parents[1] / "examples" / "reflex-builder" / "bpi2017"
    monkeypatch.syspath_prepend(str(path))
    import bau
    import bau_source
    import lens
    import ontology
    import review_context
    return bau, bau_source, lens, ontology, review_context


def _trace(index, *, duration, event_count=6):
    start = datetime(2020, 1, 1, tzinfo=UTC) + timedelta(days=index * 20)
    return [
        Event(event_id=f"test:{index}:{j}", event_type=("O_Create Offer" if j % 3 == 0 else
              "W_Validate" if j % 3 == 1 else "A_Submitted"),
              event_time=start + timedelta(hours=duration * j / (event_count - 1)),
              entity_ids=(f"case-{index}",), attributes={"org:resource": f"R{j % 2}"},
              source="synthetic-test")
        for j in range(event_count)]


def test_source_profile_is_measured_and_mapping_not_model_inference(tmp_path, monkeypatch):
    _, _, _, ontology, _ = _example_imports(monkeypatch)
    source = tmp_path / "tiny.xes"
    source.write_text("""<log><trace><string key="concept:name" value="a"/>
<event><string key="concept:name" value="A"/><date key="time:timestamp" value="2020-01-01T00:00:00Z"/>
<string key="org:resource" value="r"/></event>
<event><string key="concept:name" value="B"/><date key="time:timestamp" value="2020-01-01T01:00:00Z"/></event>
</trace><trace><string key="concept:name" value="b"/>
<event><string key="concept:name" value="A"/><date key="time:timestamp" value="2020-01-01T00:00:00Z"/></event>
</trace></log>""")
    profile = ontology.profile_xes(source)
    assert profile["trace_count"] == profile["unique_case_ids"] == 2
    assert profile["event_count"] == 3
    assert profile["event_field_counts"]["org:resource"] == 1
    assert profile["event_field_types"]["time:timestamp"] == ["date"]
    report = ontology.ontology_report(profile)
    assert "No LLM auto-ontology inference" in report["limitations"]
    assert len(report["derived_features"]) == 6


def test_real_intake_contract_with_synthetic_replay_fixture(tmp_path, monkeypatch):
    bau, source, lens, _, context = _example_imports(monkeypatch)
    train = [source.batch_reference(_trace(i, duration=24 + i % 3, event_count=6 + i % 2))
             for i in range(30)]
    package = build_lens_package(
        fit_rows=train[:15], selection_rows=train[15:20], calibration_rows=train[20:],
        candidates=(lens.CANDIDATES[0],), goal="Review completed test cases",
        calibration_rate=.1, feature_metadata=lens.FEATURE_METADATA)
    path = package.save(tmp_path / "lens.json")
    traces = {row[0].entity_ids[0]: row for row in [
        _trace(40, duration=600), _trace(41, duration=800, event_count=12), _trace(42, duration=24)]}
    observations = package.score([source.batch_reference(trace) for trace in traces.values()])
    historical = build_lens_review_report(package, observations)
    result = bau.run(traces, path, historical, tmp_path / "bau")
    assert result["batch_match"]
    assert [batch["completed_cases"] for batch in result["batches"]] == [0, 2, 3]
    assert [batch["open_cases"] for batch in result["batches"]] == [3, 1, 0]
    assert result["batches"][0]["restart_verified"]
    assert result["duplicate_receipts"] == result["late_records"] == 1
    assert result["no_more_source"]["processed"] == result["no_more_reactions"]["processed"] == 0
    assert result["runtime_model_calls"] == 0 and result["external_actions"] is False
    assert len(result["final_decisions"]) == 3
    assert [row["reviews"] for row in result["batches"]][:2] == [0, 2]
    report = {**historical, "bau": result}
    html = render_lens_review_html(report, context=context.BPI_REVIEW_CONTEXT)
    assert 'id="bau"' in html and 'data-batch="3"' in html
    assert "not a live service" in html
    assert "Next batch" in html and "Start over" in html
    assert "independent batch reference" in html
    assert "runtime_artifact_sha256" in html  # stored in expandable audit data
    json.dumps(result)


def test_event_level_consumer_can_reuse_workflow_renderer():
    html = render_workflow({
        "ontology": {"source": "<test>", "facts": [{"label": "Rows", "value": "2"}],
                     "mappings": [], "derived_features": [], "limitations": "No semantic inference"},
        "bau": {"description": "Recorded event intake", "completed_label": "Scored observations",
                "batches": [{"label": "Batch 1", "source_records": 2, "open_cases": 0,
                             "completed_cases": 2, "reviews": 1, "cursor": 2, "decision_cursor": 2,
                             "note": "No duplicate", "new_reviews": [{"label": "<unsafe>", "reason": "score"}]}],
                "batch_match": True, "runtime_model_calls": 0, "external_actions": False}})
    assert "Scored observations" in html and "Measured source facts" in html
    assert "&lt;unsafe&gt;" in html and "<unsafe>" not in html
    assert "&lt;test&gt;" in html and "<test>" not in html
