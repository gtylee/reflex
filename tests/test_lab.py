import json

from reflex.lab import main, run_lab


def sample(domain):
    from datetime import datetime, timedelta, timezone
    rows = []
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for index in range(50):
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
