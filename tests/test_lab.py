import json

from reflex.lab import generate_synthetic_events, main, run_lab


def sample(domain, count=50):
    from datetime import datetime, timedelta, timezone
    rows = []
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for index in range(count):
        common = {"event_id": f"{domain}-{index}", "event_time": (start + timedelta(hours=index)).isoformat(),
                  "entity_ids": [f"e-{index % 4}"]}
        if domain == "payment-exception":
            attrs = {"amount": 30 + index % 9, "status": "settled"}
        else:
            attrs = {"companies": ["A"], "portfolio_holdings": {"A": .1 + index % 4 * .01},
                     "headline": f"A update {index}"}
        rows.append({**common, "attributes": attrs})
    return rows


def test_lab_pairs_heldout_across_stress_scenarios_and_keeps_labels_evaluator_only():
    for domain in ("payment-exception", "portfolio-news"):
        report = run_lab(domain=domain, events=sample(domain))
        assert set(report["scenarios"]) == {"clean", "feature_shift", "wording_shift", "source_mix", "missing_fields"}
        for name, scenario in report["scenarios"].items():
            assert scenario["evaluation_labels_opened_after_prediction"] is True
            assert scenario["label_count"] > 0 if name in {"feature_shift", "missing_fields"} else scenario["label_count"] == 0
            assert len(scenario["input_ids"]) == scenario["holdout_count"]
            assert set(scenario["metrics"]) == {"locked_rules", "llm_mapping_only",
                "llm_condition_selection", "typed_review_policy", "free_form_classification_test_double"}
        assert report["provider"] == "deterministic-test-double"
        assert "general-purpose agent" in " ".join(report["limitations"])
        calibration = report["calibration"]
        assert calibration["row_count"] == 5
        assert calibration["requested_alert_rate"] == .1
        assert calibration["attainable_alert_rate"] == 0
        assert calibration["alert_count"] == 0
        assert calibration["observed_alert_rate"] == 0
        assert calibration["status"] == "inconclusive_insufficient_calibration_resolution"
        assert calibration["policy"] == "no_alert_abstain"
        assert report["lens_selection"]["threshold"] is None
        for scenario_name, scenario in report["scenarios"].items():
            assert scenario["metrics"]["locked_rules"]["predictions"] == []
            assert scenario["metrics"]["locked_rules"]["abstentions"] == scenario["holdout_count"]
            if scenario_name in {"clean", "wording_shift", "source_mix"}:
                assert scenario["label_count"] == 0
                assert scenario["metrics"]["locked_rules"]["false_positive_rate"] == 0
        assert report["scenarios"]["feature_shift"]["review_policy"]["alert_enabled"] is False
        assert report["scenarios"]["feature_shift"]["review_policy"]["threshold"] is None


def test_25_row_sample_reports_inconclusive_calibration_and_never_claims_ten_percent():
    report = run_lab(domain="payment-exception", events=sample("payment-exception", count=25))
    assert report["split_counts"]["calibration"] == 2
    calibration = report["calibration"]
    assert calibration == {
        "row_count": 2,
        "requested_alert_rate": .1,
        "attainable_alert_rate": 0,
        "alert_budget_count": 0,
        "alert_count": 0,
        "observed_alert_rate": 0,
        "status": "inconclusive_insufficient_calibration_resolution",
        "threshold": None,
        "policy": "no_alert_abstain",
    }
    assert "inconclusive" in " ".join(report["limitations"])


def test_calibration_resolution_never_exceeds_integer_alert_budget():
    report = run_lab(domain="payment-exception", events=sample("payment-exception", count=100))
    calibration = report["calibration"]
    assert calibration["row_count"] == 10
    assert calibration["alert_budget_count"] == 1
    assert calibration["alert_count"] <= calibration["alert_budget_count"]
    assert calibration["observed_alert_rate"] <= calibration["requested_alert_rate"]
    assert calibration["status"] in {"calibrated", "calibrated_rate_resolution_limited"}


def test_lab_cli_writes_comparison_report(tmp_path):
    from reflex.builder_profiles import feature_value
    events = sample("payment-exception")
    path = tmp_path / "sample.jsonl"
    path.write_text("\n".join(json.dumps(event) for event in events))
    output = tmp_path / "reports" / "reflex-lab" / "lab.json"
    assert main(["--sample", str(path), "--domain", "payment-exception", "--model", "deterministic",
                 "--out", str(output)]) == 0
    report = json.loads(output.read_text())
    assert report["scenarios"]["feature_shift"]["label_count"] > 0


def test_lab_synthetic_generators_provide_resolvable_chronological_splits():
    for domain in ("payment-exception", "portfolio-news"):
        events = generate_synthetic_events(domain, seed=29, count=2000)
        report = run_lab(domain=domain, events=events)
        assert len(events) == 2000
        assert report["split_counts"]["calibration"] >= 100
        assert report["split_counts"]["heldout"] >= 200
        times = [event["event_time"] for event in events]
        assert times == sorted(times)
        assert report["calibration"]["attainable_alert_rate"] == .1
