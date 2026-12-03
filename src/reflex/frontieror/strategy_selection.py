"""Strict schema and prompt for choosing registered OR strategy templates."""
from __future__ import annotations

import json
from typing import Any

from .solver import STRATEGY_CHOICES


STRATEGY_DESCRIPTIONS={
    "cordeau2006":{"distance_insertion":"Order requests by shortest pickup-dropoff distance, then insert the pair at the feasible position with minimum total route distance.","tightest_window_first":"Insert requests in ascending drop-off latest-time order, with minimum-distance feasible insertion for each pair."},
    "fischetti1998":{"prize_per_detour":"At each step choose the feasible insertion with greatest prize divided by added tour time.","highest_prize":"At each step choose the feasible insertion with greatest raw prize.","lowest_detour":"At each step choose the feasible insertion with the smallest added tour time."},
    "barnhart2000":{"revenue_per_demand":"Route commodities in descending revenue per demand, choosing the least-cost feasible path with residual capacity.","highest_revenue":"Route commodities in descending total revenue, choosing the least-cost feasible path with residual capacity."},
    "hoffman1993":{"most_constrained":"Branch on the uncovered flight leg with fewest compatible rotations; order rotations by cost.","first_uncovered":"Branch on the first uncovered flight leg; order rotations by cost."},
    "bodur2017":{"lowest_transport_cost":"For each facility subset, allocate scenario recourse in ascending unit transportation cost.","largest_capacity_first":"For each facility subset, allocate scenario recourse from largest-capacity facilities first, then by unit cost."},
    "nagy2015":{"first_fit_decreasing":"Sort whole pickup/delivery requests by decreasing size and place each in the first compatible vehicle load.","best_fit_decreasing":"Sort whole pickup/delivery requests by decreasing size and place each in the compatible vehicle load with least remaining capacity."}}


def strategy_schema() -> dict[str, Any]:
    properties={slug:{"type":"string","enum":choices+["abstain"]} for slug,choices in STRATEGY_CHOICES.items()}
    rationales={slug:{"type":"string","maxLength":500} for slug in STRATEGY_CHOICES}
    return {"type":"object","properties":{
        "strategies":{"type":"object","properties":properties,"required":list(properties),"additionalProperties":False},
        "rationales":{"type":"object","properties":rationales,"required":list(rationales),"additionalProperties":False}},
        "required":["strategies","rationales"],"additionalProperties":False}


def build_prompt() -> str:
    problem_summary={
        "cordeau2006":"DARP: minimize total route distance with paired pickup/drop-off, capacity, time windows, ride-time and duration constraints.",
        "fischetti1998":"Orienteering: maximize collected prize on a closed depot tour within a travel-time budget.",
        "barnhart2000":"ODIMCF: choose unsplittable paths or rejection for each commodity while respecting shared arc capacity and minimizing rejection cost.",
        "hoffman1993":"Airline crew set partitioning: cover each flight leg exactly once at minimum rotation cost, with optional base constraints.",
        "bodur2017":"Stochastic capacitated facility location: choose facilities before demand and minimize fixed plus expected scenario shipping cost.",
        "nagy2015":"VRPDDP: serve indivisible delivery and pickup requests on depot routes under vehicle capacity, minimizing distance."}
    schema=json.dumps(strategy_schema(),sort_keys=True,separators=(",",":"))
    return ("Choose one strategy from the exact per-problem allowlist below, or choose the literal value abstain for a problem if uncertain. "
            "An abstention means no candidate is created or evaluated for that problem. You are selecting a registered deterministic template; "
            "do not write or propose code, add a strategy, claim empirical performance, or invent public benchmark results. "
            "Use only the problem definitions and strategy descriptions in this prompt. Return a JSON object matching the schema exactly; "
            "each rationale must be at most 35 words.\nPROBLEMS:\n"+
            json.dumps(problem_summary,sort_keys=True,separators=(",",":"))+"\nALLOWED STRATEGIES:\n"+
            json.dumps(STRATEGY_DESCRIPTIONS,sort_keys=True,separators=(",",":"))+"\nJSON SCHEMA:\n"+schema)


def validate_selection(value: Any) -> dict[str, Any]:
    if not isinstance(value,dict) or set(value)!={"strategies","rationales"}:
        raise ValueError("response must contain exactly strategies and rationales")
    strategies=value["strategies"]; rationales=value["rationales"]
    if not isinstance(strategies,dict) or set(strategies)!=set(STRATEGY_CHOICES):
        raise ValueError("strategies must have exactly the six published problem slugs")
    if not isinstance(rationales,dict) or set(rationales)!=set(STRATEGY_CHOICES):
        raise ValueError("rationales must have exactly the six published problem slugs")
    for slug,choice in strategies.items():
        if not isinstance(choice,str) or (choice!="abstain" and choice not in STRATEGY_CHOICES[slug]):
            raise ValueError(f"unregistered strategy for {slug}: {choice!r}")
    for slug,text in rationales.items():
        if not isinstance(text,str) or len(text)>500 or len(text.split())>35:
            raise ValueError(f"invalid rationale for {slug}")
    return {"strategies":strategies,"rationales":rationales}
