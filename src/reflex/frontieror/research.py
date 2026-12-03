"""Run local model strategy selection and paired synthetic evaluation."""
from __future__ import annotations

import hashlib
import json
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from reflex.core.models.events import Event, stable_id
from reflex.core.models.policy import PolicyAction, PolicyDecision
from reflex.core.storage import EventStore

from . import __version__
from .problems import PROBLEMS, synthetic_instances
from .runner import EVALUATOR_VERSION, GENERATOR_VERSION, _validate, generate_candidates, run_candidate, sha256
from .solver import BASELINES, STRATEGY_CHOICES
from .strategy_selection import build_prompt, validate_selection
from reflex.chat_providers import CodexCliChat, CodexProviderError

WORKFLOW_VERSION="1.1.0"
POLICY_ID="frontieror.model-candidate-review"
POLICY_VERSION="1.1.0"


def _canonical_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()


def _evaluate(root: Path, split: str, seed: int, slug: str, method: str,
              strategy: str, folder: Path, cpu_seconds: int, memory_gb: int) -> dict[str, Any]:
    case=root/"runs"/split/f"seed-{seed}"/slug/method
    case.mkdir(parents=True,exist_ok=True)
    instance=synthetic_instances(seed)[slug]
    ip=case/"instance.json"; ip.write_text(json.dumps(instance,sort_keys=True)+"\n",encoding="utf-8")
    op=case/"solution.json"
    execution=run_candidate(folder,slug,ip,op,strategy,cpu_seconds,memory_gb)
    solution=execution["solution"]
    errors=_validate(slug,instance,solution) if execution["status"]=="ok" else [execution["status"]]
    feasible=execution["status"]=="ok" and not errors
    record={"split":split,"seed":seed,"problem":slug,"method":method,"strategy":strategy,
            "status":"feasible" if feasible else "infeasible","gate_score":1.0 if feasible else 0.0,
            "objective_value":solution.get("objective_value"),"sense":PROBLEMS[slug]["sense"],
            "wall_seconds":execution["wall_seconds"],"errors":errors,"stderr_tail":execution["stderr_tail"],
            "instance_sha256":sha256(ip),"solution_sha256":sha256(op) if feasible and op.exists() else None}
    return record


def _improvement(sense: str, baseline: float | None, candidate: float | None) -> float | None:
    if baseline is None or candidate is None or abs(baseline)<1e-12: return None
    return ((baseline-candidate) if sense=="min" else (candidate-baseline))/abs(baseline)


def passes_development_gate(records: list[dict[str, Any]]) -> bool:
    """Require every development case to pass before running held-out cases."""
    return bool(records) and all(record.get("gate_score")==1.0 for record in records)


def run_research(out: str | Path, *, model: str = "gpt-6-luna",
                 development_seeds: tuple[int,...]=(23,31,47),
                 heldout_seeds: tuple[int,...]=(101,103),
                 cpu_seconds: int=60, memory_gb: int=4, timeout_seconds: int=180) -> dict[str, Any]:
    """Query the real local model and evaluate only registered safe strategies."""
    root=Path(out).resolve(); root.mkdir(parents=True,exist_ok=True)
    candidates=generate_candidates(root)
    created=datetime.now(timezone.utc).isoformat()
    provider={"name":"codex-cli","model":model,"reasoning_effort":"low",
              "sandbox":"read-only","working_directory":"temporary isolated directory","call_budget":1}
    workflow={"run_id":f"frontieror-llm-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}",
              "application":"reflex.frontieror","application_version":__version__,"workflow_version":WORKFLOW_VERSION,
              "generator_version":GENERATOR_VERSION,"evaluator_version":EVALUATOR_VERSION,
              "provider":provider,"evaluation":{"development_seeds":development_seeds,"heldout_seeds":heldout_seeds,
              "cpu_seconds_per_instance":cpu_seconds,"wall_timeout_seconds":cpu_seconds+3,"memory_bytes_requested":memory_gb*1024**3,
              "memory_limit_enforced":platform.system()=="Linux","candidate_network":"none","candidate_tools":"none"},
              "data_status":"schema-compatible synthetic development and held-out instances; no sign-in, account, or submission",
              "review_policy":{"id":POLICY_ID,"version":POLICY_VERSION,"rules":["only registered strategies can be selected","independent feasibility/objective gate","zero feasibility score on any development case skips that method's held-out cases","timed-out output is always zero-score even if a file was written"]},"created_at":created}
    (root/"workflow.json").write_text(json.dumps(workflow,indent=2,sort_keys=True,default=list)+"\n",encoding="utf-8")
    evidence=[]; model_status={"status":"not_started"}; selected={}; model_event_id=None; chat=None
    prompt=None; reply=None; prompt_hash=None; response_hash=None
    try:
        chat=CodexCliChat(model=model,reasoning_effort="low",timeout=timeout_seconds,max_calls=1)
        prompt=build_prompt()
        prompt_hash=hashlib.sha256(prompt.encode()).hexdigest()
        reply,usage=chat.reply_with_usage([{"role":"user","content":prompt}])
        response_hash=hashlib.sha256(reply.encode()).hexdigest()
        provider_metadata=chat.provider_metadata()
        try: parsed=json.loads(reply)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid_model_json: response was not a JSON object: {reply[:300]!r}") from exc
        try: selection=validate_selection(parsed)
        except ValueError as exc:
            raise ValueError(f"invalid_strategy_schema: {exc}") from exc
        selected=selection["strategies"]
        proposal_obj={"provider":provider_metadata,"prompt":prompt,"prompt_sha256":prompt_hash,
                      "response":reply,"response_sha256":response_hash,"usage":usage,"selection":selection,
                      "strategy_allowlist":STRATEGY_CHOICES}
        proposal_obj["candidate_sha256"]=_canonical_hash({"provider":provider_metadata["provider"],"model":provider_metadata["model"],
                                                            "cli_version":provider_metadata["cli_version"],"prompt_sha256":proposal_obj["prompt_sha256"],
                                                            "selection":selection,"candidate_code_hashes":{s:candidates[s]["library_sha256"] for s in candidates}})
        (root/"model-proposal.json").write_text(json.dumps(proposal_obj,indent=2,sort_keys=True)+"\n",encoding="utf-8")
        model_status={"status":"valid_selection","model":model,"provider":"codex-cli",
                      "prompt_sha256":proposal_obj["prompt_sha256"],"response_sha256":response_hash,
                      "candidate_sha256":proposal_obj["candidate_sha256"],"provider_metadata":provider_metadata}
        model_event_id=stable_id(workflow["run_id"],"codex-cli-proposal")
        evidence.append(Event(event_id=model_event_id,event_type="frontieror.model_strategy_proposed",event_time=datetime.now(timezone.utc),
                              entity_ids=(model,),source="codex-cli",provenance={"prompt_sha256":proposal_obj["prompt_sha256"],
                              "response_sha256":response_hash,"candidate_sha256":proposal_obj["candidate_sha256"],
                              "cli_version":provider_metadata.get("cli_version")},payload={"selection":selected,"provider_metadata":provider_metadata},
                              schema_ref="reflex.frontieror.model-proposal@1"))
    except CodexProviderError as exc:
        model_status={"status":"provider_error","category":type(exc).__name__,"message":str(exc),
                      "provider_metadata":chat.provider_metadata() if chat else None,"prompt_sha256":prompt_hash}
        (root/"model-error.json").write_text(json.dumps(model_status,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    except ValueError as exc:
        category,message=str(exc).split(":",1) if ":" in str(exc) else ("invalid_model_reply",str(exc))
        model_status={"status":"invalid_reply","category":category,"message":message.strip(),
                      "provider_metadata":chat.provider_metadata() if chat else None,"prompt_sha256":prompt_hash,
                      "response_sha256":response_hash,"raw_response":reply}
        (root/"model-error.json").write_text(json.dumps(model_status,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    except Exception as exc:
        # Do not silently replace a failed model with a deterministic candidate.
        model_status={"status":"unexpected_error","category":type(exc).__name__,"message":str(exc),
                      "provider_metadata":chat.provider_metadata() if chat else None,"prompt_sha256":prompt_hash,
                      "response_sha256":response_hash}
        (root/"model-error.json").write_text(json.dumps(model_status,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    workflow["provider"]["call_status"]=model_status["status"]
    (root/"workflow.json").write_text(json.dumps(workflow,indent=2,sort_keys=True,default=list)+"\n",encoding="utf-8")

    outcomes={}; gates={}
    for slug in PROBLEMS:
        outcomes[slug]={"baseline":[],"model_candidate":[]}
        for seed in development_seeds:
            for method,strategy in (("baseline",BASELINES[slug]),("model_candidate",selected.get(slug))):
                if method=="model_candidate" and strategy is None: continue
                if method=="model_candidate" and strategy=="abstain":
                    outcomes[slug][method].append({"split":"development","seed":seed,"problem":slug,"method":method,
                                                   "strategy":"abstain","status":"abstained","gate_score":0.0,
                                                   "candidate_sha256":model_status.get("candidate_sha256"),
                                                   "reason":"The model explicitly abstained; no solver was run."})
                    continue
                record=_evaluate(root,"development",seed,slug,method,strategy,root/"candidates"/slug,cpu_seconds,memory_gb)
                if method=="model_candidate":
                    record["candidate_sha256"]=model_status.get("candidate_sha256")
                    if not model_event_id: record["model_status"]=model_status
                outcomes[slug][method].append(record)
        for method in ("baseline","model_candidate"):
            dev=outcomes[slug][method]
            gates[(slug,method)]=passes_development_gate(dev)
            for seed in heldout_seeds:
                if method=="model_candidate" and slug not in selected:
                    outcomes[slug][method].append({"split":"heldout","seed":seed,"problem":slug,"method":method,
                                                   "status":"skipped_no_valid_proposal","reason":"No valid structured model proposal exists; no fallback candidate was run."})
                    continue
                if method=="model_candidate" and selected.get(slug)=="abstain":
                    outcomes[slug][method].append({"split":"heldout","seed":seed,"problem":slug,"method":method,
                                                   "status":"skipped_abstention","reason":"The model abstained; no candidate was created."})
                    continue
                if not gates[(slug,method)]:
                    outcomes[slug][method].append({"split":"heldout","seed":seed,"problem":slug,"method":method,
                                                   "status":"skipped_development_gate","gate_score":0.0,
                                                   "reason":"At least one synthetic development case received zero feasibility score."})
                    continue
                strategy=BASELINES[slug] if method=="baseline" else selected.get(slug)
                if strategy is None: continue
                rec=_evaluate(root,"heldout",seed,slug,method,strategy,root/"candidates"/slug,cpu_seconds,memory_gb)
                if method=="model_candidate": rec["candidate_sha256"]=model_status.get("candidate_sha256")
                outcomes[slug][method].append(rec)

    comparisons={}
    for slug,methods in outcomes.items():
        base_by={(r.get("split"),r.get("seed")):r for r in methods["baseline"]}
        comps=[]
        for candidate in methods["model_candidate"]:
            key=(candidate.get("split"),candidate.get("seed")); baseline=base_by.get(key)
            if baseline and candidate.get("status")=="feasible" and baseline.get("status")=="feasible":
                comps.append({"split":key[0],"seed":key[1],"baseline_objective":baseline.get("objective_value"),
                              "model_objective":candidate.get("objective_value"),
                              "relative_improvement":_improvement(PROBLEMS[slug]["sense"],baseline.get("objective_value"),candidate.get("objective_value"))})
        comparisons[slug]=comps
    for slug,methods in outcomes.items():
        for method,records in methods.items():
            for record in records:
                if "gate_score" not in record: continue
                eid=stable_id(workflow["run_id"],slug,method,str(record.get("split")),str(record.get("seed")))
                event=Event(event_id=eid,event_type="frontieror.strategy_evaluated",event_time=datetime.now(timezone.utc),entity_ids=(slug,method),
                            source="reflex.frontieror.local",provenance={"workflow_version":WORKFLOW_VERSION,
                            "candidate_sha256":record.get("candidate_sha256"),"instance_sha256":record.get("instance_sha256")},
                            payload=record,parent_event_ids=(model_event_id,) if model_event_id and method=="model_candidate" else (),
                            schema_ref="reflex.frontieror.evaluation@1")
                abstained=record.get("status")=="abstained"
                action=PolicyAction.DEFER if abstained else (PolicyAction.RECORD if record["gate_score"] else PolicyAction.INVESTIGATE)
                decision=PolicyDecision(observation_id=eid,action=action,
                                        reason="Model explicitly abstained; candidate generation deferred." if abstained else ("Local independent feasibility gate passed." if record["gate_score"] else "Timeout or feasibility failure routes to investigation; no objective score credited."),
                                        policy_id=POLICY_ID,policy_version=POLICY_VERSION)
                evidence.append(event)
                evidence.append(Event(event_id=stable_id(eid,"policy"),event_type="frontieror.review_decision",event_time=datetime.now(timezone.utc),
                                      entity_ids=(slug,method),source="reflex.policy",provenance={"policy_id":POLICY_ID,"policy_version":POLICY_VERSION},
                                      payload=decision.model_dump(mode="json"),parent_event_ids=(eid,),schema_ref="reflex.policy-decision@1"))
    ledger=EventStore(root/"evidence.duckdb")
    try: ledger.add_events(evidence)
    finally: ledger.close()
    (root/"evidence.jsonl").write_text("".join(json.dumps(e.model_dump(mode="json"),sort_keys=True)+"\n" for e in evidence),encoding="utf-8")
    report={"workflow":workflow,"model":model_status,"problem_outcomes":outcomes,"baseline_comparisons":comparisons,
            "summary":{"proposed_problems":sum(value!="abstain" for value in selected.values()),"abstained_problems":sum(value=="abstain" for value in selected.values()),"feasible_model_dev_cases":sum(r["status"]=="feasible" for m in outcomes.values() for r in m["model_candidate"] if r.get("split")=="development"),
                       "model_dev_cases":sum(r.get("split")=="development" for m in outcomes.values() for r in m["model_candidate"]),
                       "model_heldout_cases_run":sum(r.get("split")=="heldout" and r["status"]=="feasible" for m in outcomes.values() for r in m["model_candidate"]),
                       "baseline_dev_cases":sum(r["status"]=="feasible" for m in outcomes.values() for r in m["baseline"] if r.get("split")=="development"),
                       "claim_boundary":"Synthetic only. No official checker, public instance download, private evaluation, registration, or submission."}}
    (root/"research-report.json").write_text(json.dumps(report,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    return report
