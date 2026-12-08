"""Northwind example boundaries; synthetic unit fixtures and optional exact sample."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib
import os
from pathlib import Path
import shutil
import sys

import pytest

from reflex.core import build_lens_package, load_lens_package
from reflex.core.models.events import NativeEvent
from reflex.review import build_lens_review_report

EXAMPLE = Path(__file__).resolve().parents[1]/"examples/reflex-builder/northwind-monitoring"


@pytest.fixture
def modules(monkeypatch):
    # Examples are standalone scripts. Isolate their local module names so they
    # cannot alias an unrelated example's lens or loader in a shared test run.
    names = ("source", "lens", "replay", "review_context", "build", "dashboard", "candidate_audit")
    previous = {name: sys.modules.pop(name, None) for name in names}
    monkeypatch.syspath_prepend(str(EXAMPLE))
    try:
        yield tuple(importlib.import_module(name) for name in names)
    finally:
        for name, value in previous.items():
            sys.modules.pop(name, None)
            if value is not None:
                sys.modules[name] = value


def _event(source, order_id, *, shipped, days=7, lines=2, shipper=1):
    return NativeEvent(event_id=f"northwind/order/{order_id}/shipped", event_type=source.EVENT,
        event_time=shipped, entity_ids=(f"Order {order_id}",), source=source.SOURCE,
        attributes={"order_id": str(order_id), "order_date": (shipped-timedelta(days=days)).date().isoformat(),
                    "line_count": lines, "shipper_id": shipper},
        provenance={"source_fingerprint": "synthetic-test-fixture", "order_header": f"fixture/{order_id}"})


def test_completion_grain_and_peer_context_are_separate_from_delay(modules):
    source, lens, *_ = modules
    shipped = datetime(1998, 1, 1, tzinfo=timezone.utc)
    e = _event(source, 1, shipped=shipped, days=7)
    slower = _event(source, 2, shipped=shipped, days=30)
    normal, slow = lens.feature_row(e), lens.feature_row(slower)
    assert normal.feature_values == {"days_to_ship": 7., "line_count": 2., "shipper_id": 1.}
    assert lens.group_key(normal) == lens.group_key(slow)
    assert normal.window_end == e.event_time
    assert normal.supporting_event_ids == (e.event_id,)
    peers = [lens.feature_row(_event(source, i, shipped=shipped, days=7)) for i in range(10,30)]
    model = lens.CANDIDATES[1].fit(peers)
    details = lens.CANDIDATES[1].explain(model, slow)
    assert details["expected_days"] == 7 and details["excess_days"] == 23
    assert details["feature_contributions"] == {"days_to_ship": 23., "line_count": 0., "shipper_id": 0.}
    short_fit = lens.CANDIDATES[1].fit(peers[:19])
    assert lens.CANDIDATES[1].review_group(short_fit, slow) == "pooled"


@pytest.mark.parametrize("alteration", ["wrong-id", "future-order-date", "missing-line-count", "fractional-shipper"])
def test_invalid_completed_event_rejects_before_scoring(modules, alteration):
    source, lens, *_ = modules
    event = _event(source, 1, shipped=datetime(1998, 1, 1, tzinfo=timezone.utc))
    attrs = dict(event.attributes)
    if alteration == "wrong-id":
        event = event.model_copy(update={"event_id": "different"})
    elif alteration == "future-order-date":
        attrs["order_date"] = "1998-01-02"
    elif alteration == "missing-line-count":
        attrs.pop("line_count")
    else:
        attrs["shipper_id"] = 1.5
    with pytest.raises(ValueError):
        lens.feature_row(event.model_copy(update={"attributes": attrs}))


def test_reloaded_package_replays_through_actual_local_stream(modules, tmp_path):
    source, lens, replay, *_ = modules
    start = datetime(1997, 1, 1, tzinfo=timezone.utc)
    events = [_event(source, i, shipped=start+timedelta(days=i), days=7 if i<54 else 35)
              for i in range(1, 57)]
    package = build_lens_package(fit_rows=[lens.feature_row(e) for e in events[:24]],
        selection_rows=[lens.feature_row(e) for e in events[24:30]],
        calibration_rows=[lens.feature_row(e) for e in events[30:42]],
        candidates=lens.CANDIDATES, goal="Synthetic completion delay compatibility check", calibration_rate=.1,
        feature_metadata=lens.FEATURE_METADATA, source_fingerprint="synthetic-test-fixture")
    path = package.save(tmp_path/"lens.json")
    package = load_lens_package(path, lens.CANDIDATES)
    assert package.candidate.version == "baseline-pooled-v1"
    held = events[42:]
    observations = package.score([lens.feature_row(e) for e in held])
    assert sum(o.value["is_anomaly"] for o in observations) == 3
    assert all(o.value["threshold"] == 0 for o in observations)
    report = build_lens_review_report(package, observations)
    assert report["flag_drivers"]["attributed_flag_count"] == 3
    invalid_source = held[0].model_copy(update={"provenance": {"source_fingerprint": "other"}})
    with pytest.raises(ValueError, match="approved source fingerprint"):
        lens.observe(invalid_source, {}, package=package)
    result = replay.run_stream(path, held, observations, tmp_path/"stream")
    assert result["case_decisions_match"] and result["full_scores_and_lineage_match"]
    assert result["source_events"] == result["runtime_observations"] == 14
    assert result["source_checkpoint"]["duplicate_count"] == result["source_checkpoint"]["late_count"] == 1
    assert result["source_checkpoint"]["status"] == "pending_schema_review"
    assert result["synthetic_breaking_schema_unscored"]
    assert result["runtime_llm_calls"] == 0 and result["external_actions"] is False
    stages = result["checkpoint_timeline"]
    assert [row["new_unique_scored"] for row in stages] == [4, 6, 4, 0]
    assert [row["cursor_line"] for row in stages] == [4, 11, 15, 15]
    assert [row["cumulative_unique_scored"] for row in stages] == [4, 10, 14, 14]
    assert sum(len(row["new_review_event_ids"]) for row in stages) == 3
    assert stages[0]["incomplete_tail_bytes"] > 0
    assert stages[1]["duplicates"] == stages[1]["late_arrivals"] == 1
    assert stages[-1]["pending_review"] and stages[-1]["new_review_event_ids"] == []


def test_candidate_audit_uses_only_earlier_complete_cases(modules):
    source, lens, *_, audit = modules
    start = datetime(1997, 1, 1, tzinfo=timezone.utc)
    fit = [lens.feature_row(_event(source, i, shipped=start+timedelta(days=i), days=7,
                                  lines=2, shipper=1)) for i in range(1, 30)]
    selection = [lens.feature_row(_event(source, i, shipped=start+timedelta(days=i),
                                        days=8, lines=1, shipper=2)) for i in range(30, 35)]
    result = audit.compare_typical_times(fit, selection)
    assert result["fit_rows"] == 29 and result["selection_rows"] == 5
    assert [row["id"] for row in result["results"] if row["participated_in_frozen_selection"]] == ["pooled", "shipper-size"]
    assert all(row["median_absolute_error_days"] == row["mean_absolute_error_days"] == 1
               for row in result["results"])
    assert result["results"][2]["selection_fallback_count"] == 5
    with pytest.raises(ValueError, match="finish before"):
        audit.compare_typical_times(fit, fit[-1:])


def test_wrong_sql_fingerprint_fails_closed(modules, tmp_path):
    source, *_ = modules
    sql = tmp_path/"modified.sql"
    sql.write_text("SELECT 1;")
    with pytest.raises(ValueError, match="pinned source digest"):
        source.load_completed_orders(tmp_path, sql)


def test_exact_sample_and_dashboard_when_source_is_available(modules, tmp_path):
    data, sql = os.environ.get("REFLEX_NORTHWIND_DATA"), os.environ.get("REFLEX_NORTHWIND_SQL")
    if not data or not sql:
        pytest.skip("set REFLEX_NORTHWIND_DATA and REFLEX_NORTHWIND_SQL to the pinned local extract")
    source, _, _, _, example, _, _ = modules
    out = tmp_path/"report"
    result = example.build(Path(data), Path(sql), out, stream=True)
    assert result["orders"] == 830 and result["completed_orders"] == 809
    assert result["abstained_missing_shipment"] == 21
    assert [p["count"] for p in result["time_blocks"].values()] == [327,105,166,211]
    assert result["selected_candidate"].endswith("baseline-pooled-v1")
    assert result["package_sha256"] == "ddd1dd85dbc68f8661ffc84b323d3009e03aa072fc5cd22ac671b93a22031478"
    audit = result["candidate_audit"]
    assert audit["fit_rows"] == 327 and audit["selection_rows"] == 105
    assert [row["median_absolute_error_days"] for row in audit["results"]] == [2.] * 6
    assert [row["mean_absolute_error_days"] for row in audit["results"]] == pytest.approx(
        [3.3904761904761904, 3.3904761904761904, 3.3904761904761904,
         3.4095238095238094, 3.3904761904761904, 3.557142857142857])
    assert audit["results"][1]["selection_fallback_count"] == 20
    assert result["threshold_days"] == 22 and result["calibration_flags"] == 8
    assert result["held_back_flags"] == 3 and result["held_back_count"] == 211
    html = (out/"review-dashboard.html").read_text()
    assert 'name="viewport"' in html and 'id="method"' in html
    assert "3 of 211" in html and "35 days" in html and "7 days" in html
    assert "max(0, 35 − 7) = 28 extra days" in html
    assert "No normalization or clustering is needed" in html
    assert 'id="ontology"' in html and 'id="bau"' in html
    assert 'id="candidate-choices"' in html and 'id="review-queue"' in html
    assert "None of the four extra alternatives improved" in html
    assert "Gaussian mixture model?" in html
    assert "queue of possible problems, not a list of proven mistakes" in html
    assert "Orders.ShipVia" in html and "FK_Orders_Shippers" in html
    assert "2,155 / 2,155" in html
    assert "1998-04-08 − 1998-03-04" in html
    assert "order_details.csv#OrderID=10924,ProductID=10" in html
    assert "not a live Northwind feed" in html
    stages = result["stream_replay"]["checkpoint_timeline"]
    assert [row["new_unique_scored"] for row in stages] == [70, 71, 70, 0]
    assert [row["cursor_line"] for row in stages] == [70, 142, 212, 212]
    assert "source structure changed at line 213" in html
    assert "177,684 bytes" in html
    assert all(order in html for order in ("Order 10924", "Order 10927", "Order 10970"))
    assert [row["new_review_event_ids"] for row in stages] == [
        [], ["northwind/order/10924/shipped", "northwind/order/10927/shipped"],
        ["northwind/order/10970/shipped"], []]
    report_only = tmp_path/"historical-only"
    no_stream = example.build(Path(data), Path(sql), report_only, stream=False)
    assert no_stream["stream_replay"] is None
    assert "Not run in this build" in (report_only/"review-dashboard.html").read_text()
    clone = tmp_path/"corrupted-extract"
    shutil.copytree(Path(data), clone)
    with (clone/"orders.csv").open("a") as f:
        f.write("fake,line\n")
    with pytest.raises(ValueError, match="differs from pinned SQL rows"):
        source.load_completed_orders(clone, Path(sql))
