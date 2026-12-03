"""Bounded offline comparison of review policies on paired synthetic cases.

This harness is a workflow check, not an evaluation of general-purpose agents.
All variants receive the same event fields and chronological split. Labels are
kept in a separate evaluator list and are only joined after predictions freeze.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Any

from .builder import OllamaChat
from .builder_profiles import feature_value


def run_lab(*, domain: str, events: list[dict[str, Any]], chat=None,
            provider: str = "deterministic-test-double") -> dict[str, Any]:
    if domain not in {"payment-exception", "portfolio-news"}:
        raise ValueError("REFLEX Lab supports payment-exception and portfolio-news synthetic cases only")
    if len(events) < 20:
        raise ValueError("at least 20 events are required for chronological training, selection, and holdout")
    ordered = sorted(events, key=lambda row: row["event_time"])
    n = len(ordered)
    train, selection = ordered[:n * 3 // 5], ordered[n * 3 // 5:n * 4 // 5]
    calibration, base_holdout = ordered[n * 4 // 5:n * 9 // 10], ordered[n * 9 // 10:]
    field = "amount" if domain == "payment-exception" else "portfolio_overlap"
    values = lambda rows: [feature_value(domain, row, field) for row in rows]
    train_values, selection_values = values(train), values(selection)
    center = median(train_values)
    deviations = [abs(v - center) for v in train_values]
    scale = median(deviations) * 1.4826 or (max(train_values) - min(train_values)) or 1.0
    # Candidate choice uses a later block inside training; calibration uses only
    # the final training block and the synthetic label set is not passed here.
    candidates = {"upper_mean": sum(train_values) / len(train_values), "upper_median": center}
    candidate = min(candidates, key=lambda name: median(abs(v - candidates[name]) for v in selection_values))
    frozen_center = sum(train_values + selection_values) / len(train_values + selection_values) if candidate.endswith("mean") else median(train_values + selection_values)
    # Calibration cutoff uses a stable chronological block; test labels stay separate.
    cal_values = values(calibration)
    cal_scores = [max(0, (v - frozen_center) / scale) for v in cal_values]
    threshold = sorted(cal_scores)[max(0, int(.9 * len(cal_scores)) - 1)]

    # Four bounded plans use identical holdout rows and no tools or actions.
    plans = {
        "locked_rules": {"strategy": "fixed registered upper-tail score", "field": field},
        "llm_mapping_only": {"strategy": "locked score; conversational field mapping", "field": field},
        "llm_condition_selection": {"strategy": "choose one registered mean/median candidate", "field": field},
        "free_form_classification_test_double": {"strategy": "simulated free-form classifier; test double only"},
    }
    model = chat or _DeterministicPlanChat()
    model_started = perf_counter()
    plans["llm_mapping_only"]["model_reply"] = model.reply([{"role": "user", "content":
        f"Map this goal to a supplied field only: review unusual {domain} values. Available field: {field}. Return {field}."}])
    plans["llm_condition_selection"]["model_reply"] = model.reply([{"role": "user", "content":
        f"Choose exactly one registered lens candidate: {candidate}. Do not produce code or tools."}])
    model_latency = perf_counter() - model_started
    scored_scenarios = {}
    for scenario in ("clean", "feature_shift", "wording_shift", "source_mix", "missing_fields"):
        held, labels, original_values = _stress(domain, base_holdout, scenario)
        # Predictions freeze before the evaluator label dictionary is consulted.
        predictions, abstained = {}, {}
        for name in ("locked_rules", "llm_mapping_only", "llm_condition_selection"):
            selected_center = center if name in {"locked_rules", "llm_mapping_only"} else candidates[candidate]
            output, abstentions = set(), set()
            for row in held:
                try:
                    value = feature_value(domain, row, field)
                except (ValueError, KeyError, TypeError):
                    abstentions.add(row["event_id"])
                    continue
                if max(0, (value - selected_center) / scale) > threshold:
                    output.add(row["event_id"])
            predictions[name], abstained[name] = output, abstentions
        # A deliberately simple simulated baseline, labelled as a test double.
        predictions["free_form_classification_test_double"] = set()
        abstained["free_form_classification_test_double"] = set()
        ground_truth = labels
        universe = {row["event_id"] for row in held}
        scored = {}
        for name, predicted in predictions.items():
            tp = len(predicted & ground_truth)
            fp = len(predicted - ground_truth)
            fn = len(ground_truth - predicted)
            scored[name] = {"correctness": (tp + len(universe - predicted - ground_truth)) / max(1, len(universe)),
                            "precision": tp / (tp + fp) if tp + fp else 0,
                            "recall": tp / (tp + fn) if tp + fn else 0,
                            "false_positive_rate": fp / max(1, len(universe - ground_truth)),
                            "abstentions": len(abstained[name]), "undetected_failures": fn,
                            "predictions": sorted(predicted), "label_count": len(ground_truth),
                            "provider_kind": "test-double" if "test_double" in name or name.startswith("locked") else provider,
                            "model_call_seconds": model_latency if name.startswith("llm_") else 0.0,
                            "token_cost": None}
        scored_scenarios[scenario] = {"metrics": scored, "holdout_count": len(held),
            "label_count": len(ground_truth), "input_ids": [row["event_id"] for row in held],
            "evaluation_labels_opened_after_prediction": True,
            "perturbation": scenario, "evaluator_labels": sorted(ground_truth)}
    return {"experiment": "reflex-lab-paired-synthetic-v1", "domain": domain,
            "input_event_count": len(events), "split_counts": {"fit": len(train), "selection": len(selection),
            "calibration": len(calibration), "heldout": len(base_holdout)},
            "same_heldout_event_ids": True, "labels_opened_after_predictions": True,
            "model_budget": {"llm_mapping_only_calls": 1, "llm_condition_selection_calls": 1,
                             "external_tools": 0, "external_actions": 0},
            "plan": plans, "lens_selection": {"candidates": list(candidates), "selected": candidate,
                "selection_metric": "median absolute deviation on later training block",
                "threshold": threshold, "calibration_rate": .1},
            "provider": provider, "model_call_seconds": model_latency,
            "provider_metadata": {"name": provider, "model": getattr(chat, "model", None),
                                  "endpoint": getattr(chat, "endpoint", None)},
            "token_cost": None, "note": "Ollama API does not expose budgeted token metering here; every plan uses the same prompts and offline event inputs. No tools or external actions are available.",
            "scenarios": scored_scenarios, "limitations": ["This is not a comparison with a deployable general-purpose agent.",
                "Synthetic cases do not estimate real-world performance.",
                "The free-form row is a canned test double, not an actual agent baseline.",
                "LLM mapping and candidate selection are constrained prompts, not proof of reasoning quality."]}


def _stress(domain: str, holdout: list[dict[str, Any]], scenario: str):
    rows = deepcopy(holdout)
    values = [feature_value(domain, row, "amount" if domain == "payment-exception" else "portfolio_overlap") for row in rows]
    baseline = max(values) if values else 0
    evaluator_labels = {row["event_id"] for row, value in zip(rows, values, strict=True) if value == baseline}
    original = {row["event_id"]: value for row, value in zip(rows, values, strict=True)}
    for index, row in enumerate(rows):
        attrs = row.setdefault("attributes", row)
        if scenario == "feature_shift" and index % 3 == 0:
            if domain == "payment-exception":
                attrs["amount"] = max(500.0, float(attrs.get("amount", 0)))
            else:
                holdings = attrs.get("portfolio_holdings", {})
                if attrs.get("companies"):
                    holdings = dict(holdings)
                    holdings[attrs["companies"][0]] = .98
                    attrs["portfolio_holdings"] = holdings
            evaluator_labels.add(row["event_id"])
        elif scenario == "wording_shift" and domain == "portfolio-news":
            attrs["headline"] = "Update: " + str(attrs.get("headline", ""))
        elif scenario == "source_mix" and index % 2 == 0:
            row["source"] = "synthetic-alternate-feed"
        elif scenario == "missing_fields" and index % 2 == 0:
            if domain == "payment-exception":
                attrs.pop("amount", None)
            else:
                attrs.pop("portfolio_holdings", None)
        try:
            value = feature_value(domain, row, "amount" if domain == "payment-exception" else "portfolio_overlap")
            # Synthetic evaluator rule is registered before any predictions.
            if scenario == "clean" and value >= baseline:
                evaluator_labels.add(row["event_id"])
        except (ValueError, KeyError, TypeError):
            pass
    return rows, evaluator_labels, original


class _DeterministicPlanChat:
    def reply(self, messages):
        return "Use only the registered field and candidate provided; no code or action." 


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="reflex lab", description=__doc__)
    parser.add_argument("--sample", required=True)
    parser.add_argument("--domain", choices=("payment-exception", "portfolio-news"), required=True)
    parser.add_argument("--out", default="reflex-lab-report.json")
    parser.add_argument("--model", choices=("ollama", "deterministic"), default="deterministic")
    args = parser.parse_args(argv)
    events = [json.loads(line) for line in Path(args.sample).read_text().splitlines() if line.strip()]
    model = OllamaChat() if args.model == "ollama" else _DeterministicPlanChat()
    report = run_lab(domain=args.domain, events=events, chat=model,
                     provider="ollama" if args.model == "ollama" else "deterministic-test-double")
    Path(args.out).write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"report": args.out, "scenarios": list(report["scenarios"]),
                      "provider": report["provider"]}, indent=2))
    return 0


__all__ = ["run_lab", "main"]
