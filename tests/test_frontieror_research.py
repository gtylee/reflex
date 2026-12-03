"""Regression checks for bounded strategy proposals and local feasibility gates."""
from __future__ import annotations

import pytest
import subprocess

from reflex.frontieror.problems import PROBLEMS, synthetic_instances
from reflex.frontieror import runner
from reflex.frontieror.research import passes_development_gate
from reflex.frontieror.runner import _validate
from reflex.frontieror.solver import BASELINES, SOLVERS, STRATEGY_CHOICES
from reflex.frontieror.strategy_selection import validate_selection


@pytest.mark.parametrize("seed", [23, 47, 101])
def test_registered_strategies_return_feasible_solutions(seed: int) -> None:
    instances=synthetic_instances(seed)
    for slug in PROBLEMS:
        for strategy in STRATEGY_CHOICES[slug]:
            solution=SOLVERS[slug](instances[slug],strategy)
            assert _validate(slug,instances[slug],solution)==[], (seed,slug,strategy,solution)


def test_proposal_schema_accepts_registered_choices_and_explicit_abstain() -> None:
    result={"strategies":{slug:BASELINES[slug] for slug in PROBLEMS},
            "rationales":{slug:"The registered baseline is a safe choice." for slug in PROBLEMS}}
    assert validate_selection(result)==result
    result["strategies"]["nagy2015"]="abstain"
    assert validate_selection(result)["strategies"]["nagy2015"]=="abstain"


def test_proposal_schema_rejects_unregistered_strategy() -> None:
    result={"strategies":{slug:BASELINES[slug] for slug in PROBLEMS},
            "rationales":{slug:"Reason." for slug in PROBLEMS}}
    result["strategies"]["cordeau2006"]="write_and_run_solver.py"
    with pytest.raises(ValueError,match="unregistered strategy"):
        validate_selection(result)


def test_any_zero_development_score_closes_heldout_gate() -> None:
    assert passes_development_gate([{"gate_score":1.0},{"gate_score":1.0}])
    assert not passes_development_gate([{"gate_score":1.0},{"gate_score":0.0}])
    assert not passes_development_gate([])


def test_hard_timeout_ignores_solution_file_even_if_written(tmp_path,monkeypatch) -> None:
    def fake_timeout(argv,**kwargs):
        output=Path(argv[argv.index("--output")+1])
        output.write_text('{"objective_value": 0}')
        raise subprocess.TimeoutExpired(argv,timeout=1)
    from pathlib import Path
    monkeypatch.setattr(runner.subprocess,"run",fake_timeout)
    output=tmp_path/"solution.json"
    result=runner.run_candidate(tmp_path,"cordeau2006",tmp_path/"instance.json",output,
                                "distance_insertion",cpu_seconds=1,memory_gb=4)
    assert result["status"]=="timeout"
    assert result["solution"]=={}
