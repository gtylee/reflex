"""Bounded offline comparison of review policies on paired synthetic cases.

This harness is a workflow check, not an evaluation of general-purpose agents.
All variants receive the same event fields and chronological split. Labels are
kept in a separate evaluator list and are only joined after predictions freeze.
"""

from __future__ import annotations

import json
import math
import random
from copy import deepcopy
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Any
from pydantic import BaseModel, ConfigDict, Field

from .builder import OllamaChat
from .chat_providers import CodexCliChat, CodexProviderError
from .builder_profiles import feature_value


class LabReviewPolicy(BaseModel):
    """Typed, review-only policy selected from fixed variants."""
    model_config = ConfigDict(frozen=True, extra="forbid")
    candidate: str
    source_field: str
    comparator: str = ">"
    threshold: float | None
    alert_enabled: bool = True
    abstain_on_missing: bool = True
    review_only: bool = True
    external_actions: bool = False


def _model_call(model, messages):
    if hasattr(model, "reply_with_usage"):
        return model.reply_with_usage(messages)
    return model.reply(messages), {}


def generate_synthetic_events(domain: str, *, seed: int = 17, count: int = 2000) -> list[dict[str, Any]]:
    """Create varied, chronological, unlabeled profile events for Lab validation."""
    if domain not in {"payment-exception", "portfolio-news"} or count < 500:
        raise ValueError("choose a supported domain and at least 500 synthetic rows")
    rng = random.Random(seed)
    from datetime import datetime, timedelta, timezone
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    rows = []
    for i in range(count):
        day = i // 6
        at = start + timedelta(days=day, minutes=(i % 6) * 240)
        account = f"acct-{i % 40:03d}"
        common = {"event_id": f"lab-{domain}-{seed}-{i:05d}", "event_type":
                  "payment.review" if domain == "payment-exception" else "news.story",
                  "event_time": at.isoformat(), "entity_ids": [account],
                  "source": "synthetic-primary" if i % 7 else "synthetic-secondary"}
        if domain == "payment-exception":
            quarter_close = day % 30 >= 27
            seasonal = 12 * math.sin(2 * math.pi * day / 90) + (32 if quarter_close else 0)
            amount = max(1.0, rng.gauss(65 + seasonal, 12))
            attrs = {"amount": round(amount, 2), "status": "settled", "exception_code": "",
                     "period_tag": "quarter_close" if quarter_close else "regular"}
        else:
            overlap = min(.95, max(.01, rng.gauss(.22 + .04 * math.sin(2 * math.pi * day / 90), .08)))
            attrs = {"companies": [f"co-{i % 15:02d}"],
                     "portfolio_holdings": {f"co-{i % 15:02d}": round(overlap, 4)},
                     "headline": f"Routine company update {i % 80}"}
        rows.append({**common, "attributes": attrs})
    return rows


def run_lab(*, domain: str, events: list[dict[str, Any]], chat=None,
            provider: str = "deterministic-test-double") -> dict[str, Any]:
    if domain not in {"payment-exception", "portfolio-news"}:
        raise ValueError("REFLEX Lab supports payment-exception and portfolio-news synthetic cases only")
    if len(events) < 20:
        raise ValueError("at least 20 events are required for chronological training, selection, and holdout")
    ordered = sorted(events, key=lambda row: row["event_time"])
    n = len(ordered)
    train, selection = ordered[:n * 6 // 10], ordered[n * 6 // 10:n * 8 // 10]
    calibration, base_holdout = ordered[n * 8 // 10:n * 9 // 10], ordered[n * 9 // 10:]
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
    requested_alert_rate = .10
    calibration_alert_budget = int(requested_alert_rate * len(cal_scores))
    attainable_alert_rate = calibration_alert_budget / len(cal_scores) if cal_scores else 0.0
    if calibration_alert_budget == 0:
        # A threshold estimated from fewer than ten calibration rows cannot
        # support even one alert while respecting the requested 10% budget.
        # Mark the run inconclusive and make the policy explicitly no-alert.
        threshold = None
        calibration_alert_count = 0
        calibration_alert_rate = 0.0
        calibration_status = "inconclusive_insufficient_calibration_resolution"
        alert_enabled = False
    else:
        # Strict greater-than scoring means choosing the value just below the
        # permitted upper tail yields at most the integer alert budget, even
        # when calibration scores tie.
        threshold = sorted(cal_scores)[len(cal_scores) - calibration_alert_budget - 1]
        calibration_alert_count = sum(score > threshold for score in cal_scores)
        calibration_alert_rate = calibration_alert_count / len(cal_scores)
        calibration_status = ("calibrated" if attainable_alert_rate >= requested_alert_rate
                              else "calibrated_rate_resolution_limited")
        alert_enabled = True

    # Four bounded plans use identical holdout rows and no tools or actions.
    plans = {
        "locked_rules": {"strategy": "fixed registered upper-tail score", "field": field},
        "llm_mapping_only": {"strategy": "locked score; conversational field mapping", "field": field},
        "llm_condition_selection": {"strategy": "choose one registered mean/median candidate", "field": field},
        "free_form_classification_test_double": {"strategy": "simulated free-form classifier; test double only"},
    }
    model = chat or _DeterministicPlanChat()
    model_started = perf_counter()
    mapping_reply, mapping_usage = _model_call(model, [{"role": "user", "content":
        f"Return exactly this registered field and nothing else: {field}. Goal: review unusual {domain} values."}])
    selection_reply, selection_usage = _model_call(model, [{"role": "user", "content":
        f"Choose exactly one registered lens candidate from upper_mean, upper_median. Reply with its exact name only."}])
    mapping_valid = mapping_reply.strip() == field
    llm_candidate = selection_reply.strip()
    selection_valid = llm_candidate in candidates
    if not selection_valid:
        llm_candidate = None
    plans["llm_mapping_only"]["model_reply"] = mapping_reply
    plans["llm_condition_selection"]["model_reply"] = selection_reply
    model_latency = perf_counter() - model_started
    scored_scenarios = {}
    scenario_policies = {}
    for scenario in ("clean", "feature_shift", "wording_shift", "source_mix", "missing_fields"):
        held, labels, original_values = _stress(domain, base_holdout, scenario)
        # Predictions freeze before the evaluator label dictionary is consulted.
        predictions, abstained = {}, {}
        for name, selected_name in (("locked_rules", "upper_median"),
                                     ("llm_mapping_only", "upper_median"),
                                     ("llm_condition_selection", llm_candidate),
                                     ("typed_review_policy", "upper_median")):
            if name == "llm_mapping_only" and not mapping_valid or name == "llm_condition_selection" and not selection_valid:
                predictions[name], abstained[name] = set(), {row["event_id"] for row in held}
                continue
            if not alert_enabled:
                predictions[name], abstained[name] = set(), {row["event_id"] for row in held}
                if name == "typed_review_policy":
                    policy = LabReviewPolicy(candidate=selected_name, source_field=field,
                                             threshold=None, alert_enabled=False)
                    scenario_policies[scenario] = policy.model_dump(mode="json")
                continue
            selected_center = center if selected_name.endswith("median") else candidates[selected_name]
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
            if name == "typed_review_policy":
                policy = LabReviewPolicy(candidate=selected_name, source_field=field,
                                         threshold=threshold, alert_enabled=alert_enabled)
                scenario_policies[scenario] = policy.model_dump(mode="json")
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
                            "recall": tp / (tp + fn) if tp + fn else None,
                            "false_positive_rate": fp / max(1, len(universe - ground_truth)),
                            "abstentions": len(abstained[name]), "undetected_failures": fn,
                            "predictions": sorted(predicted), "label_count": len(ground_truth),
                            "provider_kind": "test-double" if "test_double" in name or name.startswith("locked") else provider,
                            "model_call_seconds": model_latency if name.startswith("llm_") else 0.0,
                            "token_cost": ((mapping_usage.get("prompt_eval_count", 0) + mapping_usage.get("eval_count", 0))
                                           if name == "llm_mapping_only" and mapping_usage else
                                           (selection_usage.get("prompt_eval_count", 0) + selection_usage.get("eval_count", 0))
                                           if name == "llm_condition_selection" and selection_usage else None)}
        scored_scenarios[scenario] = {"metrics": scored, "holdout_count": len(held),
            "label_count": len(ground_truth), "input_ids": [row["event_id"] for row in held],
            "review_policy": scenario_policies[scenario],
            "evaluation_labels_opened_after_prediction": True,
            "perturbation": scenario, "evaluator_labels": sorted(ground_truth)}
    provider_details = (chat.provider_metadata() if chat is not None and hasattr(chat, "provider_metadata")
                       else {"name": provider, "model": getattr(chat, "model", None),
                             "endpoint": getattr(chat, "endpoint", None)})
    return {"experiment": "reflex-lab-paired-synthetic-v1", "domain": domain,
            "input_event_count": len(events), "split_counts": {"fit": len(train), "selection": len(selection),
            "calibration": len(calibration), "heldout": len(base_holdout)},
            "same_heldout_event_ids": True, "labels_opened_after_predictions": True,
            "model_budget": {"llm_mapping_only_calls": 1, "llm_condition_selection_calls": 1,
                             "external_tools": 0, "external_actions": 0},
            "plan": plans, "lens_selection": {"candidates": list(candidates), "training_selected": candidate,
                "llm_selected": llm_candidate,
                "llm_selection_valid": selection_valid,
                "llm_mapping_valid": mapping_valid,
                "selection_metric": "median absolute deviation on later training block",
                "threshold": threshold, "calibration_rate": requested_alert_rate},
            "calibration": {"row_count": len(calibration),
                "requested_alert_rate": requested_alert_rate,
                "attainable_alert_rate": attainable_alert_rate,
                "alert_budget_count": calibration_alert_budget,
                "alert_count": calibration_alert_count,
                "observed_alert_rate": calibration_alert_rate,
                "status": calibration_status,
                "threshold": threshold,
                "policy": "threshold" if alert_enabled else "no_alert_abstain"},
            "provider": provider, "model_call_seconds": model_latency,
            "provider_metadata": provider_details,
            "token_cost": {"mapping": mapping_usage, "condition_selection": selection_usage},
            "note": "Token usage is model-reported when available; it is not an external billing estimate. All variants use the same offline event inputs. No tools or external actions are available.",
            "scenarios": scored_scenarios, "limitations": ["This is not a comparison with a deployable general-purpose agent.",
                "Synthetic cases do not estimate real-world performance.",
                "The free-form row is a canned test double, not an actual agent baseline.",
                "LLM mapping and candidate selection are constrained prompts, not proof of reasoning quality.",
                f"Calibration has {len(calibration)} rows: requested alert rate {requested_alert_rate:.0%}, "
                f"attainable rate {attainable_alert_rate:.1%}; status is {calibration_status}. "
                "Small calibration samples may be inconclusive and force review policies to abstain."]}


def _stress(domain: str, holdout: list[dict[str, Any]], scenario: str):
    rows = deepcopy(holdout)
    values = [feature_value(domain, row, "amount" if domain == "payment-exception" else "portfolio_overlap") for row in rows]
    evaluator_labels = set()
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
        elif scenario == "missing_fields" and index == 0:
            # Inject a known positive, then remove its required measurement.
            if domain == "payment-exception":
                attrs["amount"] = 500.0
            elif attrs.get("companies"):
                holdings = dict(attrs.get("portfolio_holdings", {}))
                holdings[attrs["companies"][0]] = .98
                attrs["portfolio_holdings"] = holdings
            evaluator_labels.add(row["event_id"])
            if domain == "payment-exception":
                attrs.pop("amount", None)
            else:
                attrs.pop("portfolio_holdings", None)
        elif scenario == "missing_fields" and index % 2 == 0:
            if domain == "payment-exception":
                attrs.pop("amount", None)
            else:
                attrs.pop("portfolio_holdings", None)
        try:
            value = feature_value(domain, row, "amount" if domain == "payment-exception" else "portfolio_overlap")
            # Clean, wording-only and source-only stress contain no positives by
            # construction; feature_shift positives are the injected values.
        except (ValueError, KeyError, TypeError):
            pass
    return rows, evaluator_labels, original


class _DeterministicPlanChat:
    def reply(self, messages):
        prompt = messages[-1]["content"]
        if "registered field" in prompt:
            return "amount" if "payment-exception" in prompt else "portfolio_overlap"
        return "upper_median"


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="reflex lab", description=__doc__)
    parser.add_argument("--sample")
    parser.add_argument("--synthetic-rows", type=int, default=0,
                         help="generate seeded, unlabeled events instead of reading --sample")
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--domain", choices=("payment-exception", "portfolio-news"), required=True)
    parser.add_argument("--out", default="reflex-lab-report.json")
    parser.add_argument("--model", choices=("ollama", "deterministic", "codex"), default="deterministic")
    args = parser.parse_args(argv)
    if args.synthetic_rows:
        events = generate_synthetic_events(args.domain, seed=args.seed, count=args.synthetic_rows)
    elif args.sample:
        events = [json.loads(line) for line in Path(args.sample).read_text().splitlines() if line.strip()]
    else:
        parser.error("provide --sample or --synthetic-rows")
    try:
        model = (CodexCliChat() if args.model == "codex" else
                 OllamaChat() if args.model == "ollama" else _DeterministicPlanChat())
    except CodexProviderError as error:
        print(json.dumps({"error": str(error), "provider": "codex-cli"}, indent=2))
        return 2
    provider = "codex-cli" if args.model == "codex" else (
        "ollama" if args.model == "ollama" else "deterministic-test-double")
    try:
        report = run_lab(domain=args.domain, events=events, chat=model, provider=provider)
    except CodexProviderError as error:
        print(json.dumps({"error": str(error), "provider": model.provider_metadata()}, indent=2))
        return 2
    output_path = Path(args.out)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"report": args.out, "scenarios": list(report["scenarios"]),
                      "provider": report["provider"]}, indent=2))
    return 0


__all__ = ["run_lab", "main"]
