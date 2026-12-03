"""Versioned generator, constrained subprocess evaluator, and REFLEX audit trail."""
from __future__ import annotations

import ast
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from reflex.core.models.events import Event, stable_id
from reflex.core.models.policy import PolicyAction, PolicyDecision
from reflex.core.storage import EventStore
from . import __version__
from .problems import PROBLEMS, synthetic_instances

GENERATOR_VERSION = "frontieror-generator@0.1.0"
EVALUATOR_VERSION = "local-evaluator@0.1.0"
POLICY_ID = "frontieror.research-review"
POLICY_VERSION = "0.1.0"
ALLOWED_IMPORTS = {"itertools", "math", "json", "sys", "argparse"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate_candidates(out: Path) -> dict[str, dict[str, str]]:
    source = Path(__file__).with_name("solver.py").read_text(encoding="utf-8")
    source_tree = ast.parse(source)
    imports = {alias.name.split(".")[0] for node in ast.walk(source_tree) if isinstance(node, ast.Import) or isinstance(node, ast.ImportFrom) and node.module != "__future__" for alias in node.names}
    if imports - ALLOWED_IMPORTS:
        raise ValueError(f"candidate generator source imports disallowed modules: {sorted(imports - ALLOWED_IMPORTS)}")
    found = {}
    for slug in PROBLEMS:
        folder = out / "candidates" / slug
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "solver.py").write_text(source, encoding="utf-8")
        wrapper = '''"""Generated entry point; do not hand-edit candidate artifacts."""\nimport sys\nsys.path.insert(0,__file__.rsplit("/",1)[0])\nfrom solver import SOLVERS\nimport argparse, json\np=argparse.ArgumentParser()\np.add_argument("--problem",required=True); p.add_argument("--instance",required=True); p.add_argument("--output",required=True); p.add_argument("--time-limit",type=int,default=60)\na=p.parse_args()\nwith open(a.instance,encoding="utf-8") as f: data=json.load(f)\nresult=SOLVERS[a.problem](data)\nwith open(a.output,"w",encoding="utf-8") as f: json.dump(result,f,sort_keys=True)\n'''
        (folder / "solve.py").write_text(wrapper, encoding="utf-8")
        found[slug] = {"source": str(folder / "solve.py"), "source_sha256": sha256(folder / "solve.py"), "library_sha256": sha256(folder / "solver.py"), "generator": GENERATOR_VERSION, "label": "deterministic template baseline; no manual post-generation edits"}
    return found


def _validate(slug: str, d: dict[str, Any], s: dict[str, Any]) -> list[str]:
    errors=[]
    if not isinstance(s,dict) or "objective_value" not in s: return ["missing objective_value"]
    try: objective=float(s["objective_value"])
    except (TypeError,ValueError): return ["objective_value is not numeric"]
    if not (objective==objective and abs(objective)<1e100): errors.append("objective_value is not finite")
    if slug=="cordeau2006":
        nodes={n["node_id"]:n for n in d["nodes"]}; seen=[]
        for v,r in s.get("routes",{}).items():
            if len(r)<2 or r[0]!=0 or r[-1]!=2*d["num_users"]+1: errors.append(f"vehicle {v} route endpoints invalid"); continue
            load=0
            for node in r[1:-1]:
                if node not in nodes: errors.append("unknown route node"); continue
                seen.append(node); load+=nodes[node]["load"]
                if load<0 or load>d["vehicle_capacity"]: errors.append("vehicle load exceeds bounds")
            if load!=0: errors.append("vehicle returns with nonzero load")
        expected={n["node_id"] for n in d["nodes"] if n["node_type"] in ("pickup","dropoff")}
        if set(seen)!=expected or len(seen)!=len(set(seen)): errors.append("requests are not served exactly once")
        if set(s.get("ride_times",{}))!={str(i) for i in range(d["num_users"])}: errors.append("ride time keys incomplete")
    elif slug=="fischetti1998":
        tour=s.get("tour",[]); depot=d["depot"]
        if len(tour)<4 or tour[0]!=depot or tour[-1]!=depot: errors.append("tour must be a nontrivial closed depot tour")
        if len(tour[:-1])!=len(set(tour[:-1])): errors.append("tour repeats a city")
        t=sum(d["travel_times"][f"({min(a,b)},{max(a,b)})"] for a,b in zip(tour,tour[1:])) if len(tour)>1 else 0
        if t>d["t0"]: errors.append("tour exceeds time budget")
        if abs(objective-sum(float(d["prizes"][str(i)]) for i in set(tour[:-1])))>1e-6: errors.append("objective does not match visited prizes")
    elif slug=="barnhart2000":
        rs={x["commodity_id"]:x for x in s.get("commodities",[])}; arcs={a["arc_id"]:a for a in d["network"]["arcs"]}; used={a["arc_id"]:0 for a in arcs.values()}
        if set(rs)!={c["commodity_id"] for c in d["commodities"]["commodity_list"]}: errors.append("commodity results incomplete")
        cost=0
        for c in d["commodities"]["commodity_list"]:
            r=rs.get(c["commodity_id"],{}); path=r.get("path_arcs",[])
            if r.get("rejected"): cost+=c["artificial_arc_cost"]; continue
            at=c["origin"]
            for step in path:
                a=arcs.get(step.get("arc_id"))
                if not a or a["from_node"]!=at or a["to_node"]!=step.get("to"): errors.append("commodity path is disconnected"); break
                at=a["to_node"]; used[a["arc_id"]]+=c["demand"]
            if at!=c["destination"]: errors.append("commodity path does not reach destination")
        if any(used[i]>a["capacity"] for i,a in arcs.items()): errors.append("arc capacity exceeded")
        if abs(objective-cost)>1e-6: errors.append("objective does not match rejection cost")
    elif slug=="hoffman1993":
        selected=s.get("selected_rotations",[]); cover=[0]*d["dimensions"]["num_rows"]
        for j in selected:
            if j<0 or j>=len(d["cost_vector"]): errors.append("unknown rotation"); continue
            for row in d["constraint_matrix_A"]["columns"][j]: cover[row]+=1
        if any(x!=1 for x in cover): errors.append("flight legs are not covered exactly once")
        if abs(objective-sum(d["cost_vector"][j] for j in selected))>1e-6: errors.append("objective does not match selected rotation costs")
    elif slug=="bodur2017":
        opened=set(s.get("open_facilities",[])); y=s.get("y",{}); ex=0.0
        for i in opened:
            if i<0 or i>=d["num_facilities"]: errors.append("unknown facility")
        for scenario in d["scenarios"]:
            fy=y.get(str(scenario["id"]),{}); total=[0.0]*d["num_customers"]
            for i in range(d["num_facilities"]):
                row=fy.get(str(i),{}); used=0.0
                for j in range(d["num_customers"]):
                    q=float(row.get(str(j),0)); total[j]+=q; used+=q
                    if q<-1e-8: errors.append("negative shipment")
                    ex+=scenario["probability"]*q*d["transportation_costs"][i][j]
                if used>d["facilities"][i]["capacity"]+1e-7: errors.append("facility capacity exceeded")
                if i not in opened and used>1e-7: errors.append("closed facility ships goods")
            if any(total[j]+1e-7<scenario["demands"][j] for j in range(d["num_customers"])): errors.append("scenario demand unmet")
        ex+=sum(d["facilities"][i]["opening_cost"] for i in opened)
        if abs(objective-ex)>1e-5: errors.append("objective does not match expected cost")
    elif slug=="nagy2015":
        n=d["num_customers"]; seen_d=[]; seen_p=[]; distance=0
        for route in s.get("routes",[]):
            if len(route)<3 or route[0]!=0 or route[-1]!=0: errors.append("route endpoints invalid"); continue
            load=sum(d["customers"][x-1]["delivery_demand"] for x in route[1:-1] if 1<=x<=n)
            if load>d["vehicle_capacity"]: errors.append("outbound load exceeds capacity")
            for x in route[1:-1]:
                if 1<=x<=n: seen_d.append(x)
                elif n<x<=2*n: seen_p.append(x-n)
                else: errors.append("unknown expanded customer node")
            # each picked-up load accumulates after its stop
            picked=0
            for x in route[1:-1]:
                if x>n: picked+=d["customers"][x-n-1]["pickup_demand"]
                if picked+sum(d["customers"][z-1]["delivery_demand"] for z in route[1:-1] if z<=n and route.index(z)>=route.index(x))>d["vehicle_capacity"]: errors.append("mixed load exceeds capacity"); break
            distance+=sum(d["distance_matrix"][a if a<=n else a-n][b if b<=n else b-n] for a,b in zip(route,route[1:]))
        expd=[c["id"] for c in d["customers"] if c["delivery_demand"]]; expp=[c["id"] for c in d["customers"] if c["pickup_demand"]]
        if sorted(seen_d)!=sorted(expd) or sorted(seen_p)!=sorted(expp): errors.append("delivery or pickup request missing/duplicated")
        if distance!=objective: errors.append("objective does not match route distance")
    return errors


def run(out: str | Path, seed: int = 23, cpu_seconds: int = 60, memory_gb: int = 4) -> dict[str, Any]:
    root=Path(out).resolve(); root.mkdir(parents=True,exist_ok=True)
    instances=synthetic_instances(seed); candidates=generate_candidates(root)
    run_id=f"frontieror-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}-{seed}"
    memory_limit_enforced = platform.system() != "Darwin"
    workflow={"run_id":run_id,"application":"reflex.frontieror","application_version":__version__,"workflow_version":"1.0.0","generator_version":GENERATOR_VERSION,"evaluator_version":EVALUATOR_VERSION,"policy":{"id":POLICY_ID,"version":POLICY_VERSION,"rules":["record feasible outputs","investigate invalid or timed out candidates","defer unsupported claims beyond synthetic schema checks"]},"limits":{"cpu_seconds_per_instance":cpu_seconds,"memory_bytes_requested":memory_gb*1024**3,"memory_limit_enforced":memory_limit_enforced,"memory_limit_note":"The current managed macOS host rejects RLIMIT_AS changes; no hard 4 GiB address-space cap was applied." if not memory_limit_enforced else "4 GiB address-space cap applied.","wall_seconds_per_instance":cpu_seconds+3,"network":"not provided to generated candidate; imports statically allowlisted","tools":"none"},"seed":seed,"data_status":"synthetic schema-compatible instances; challenge downloads and checkers require sign-in; no account created","created_at":datetime.now(timezone.utc).isoformat()}
    (root/"workflow.json").write_text(json.dumps(workflow,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    evidence=[]; results={}
    for slug,d in instances.items():
        case=root/"instances"/slug; case.mkdir(parents=True,exist_ok=True); ip=case/"instance.json"; ip.write_text(json.dumps(d,sort_keys=True)+"\n",encoding="utf-8")
        op=case/"solution.json"; cfolder=root/"candidates"/slug
        def limits():
            import resource
            resource.setrlimit(resource.RLIMIT_CPU,(cpu_seconds,cpu_seconds+1))
            cap=memory_gb*1024**3
            if hasattr(resource,"RLIMIT_AS"):
                try:
                    resource.setrlimit(resource.RLIMIT_AS,(cap,cap))
                except (OSError, ValueError):
                    pass
        env={"PATH":os.environ.get("PATH",""),"PYTHONPATH":"","PYTHONDONTWRITEBYTECODE":"1","OMP_NUM_THREADS":"2","HOME":str(case)}
        start=time.perf_counter(); status="ok"; stderr=""
        try:
            proc=subprocess.run([sys.executable,"-I",str(cfolder/"solve.py"),"--problem",slug,"--instance",str(ip),"--output",str(op),"--time-limit",str(cpu_seconds)],cwd=cfolder,env=env,capture_output=True,text=True,timeout=cpu_seconds+3,preexec_fn=limits if os.name=="posix" else None)
            if proc.returncode: status="error"; stderr=proc.stderr[-2000:]
        except subprocess.TimeoutExpired: status="timeout"
        elapsed=time.perf_counter()-start; solution=json.loads(op.read_text()) if status=="ok" and op.exists() else {}
        errors=_validate(slug,d,solution) if status=="ok" else [status]
        accepted=status=="ok" and not errors
        result={"problem":slug,"problem_name":PROBLEMS[slug]["name"],"data_kind":"synthetic","status":"feasible" if accepted else "rejected","objective_value":solution.get("objective_value"),"sense":PROBLEMS[slug]["sense"],"wall_seconds":round(elapsed,6),"errors":errors,"stderr_tail":stderr,"candidate":candidates[slug],"instance_sha256":sha256(ip),"solution_sha256":sha256(op) if op.exists() else None}
        results[slug]=result
        event_id=stable_id(run_id,slug,"candidate-evaluation")
        event=Event(event_id=event_id,event_type="frontieror.candidate_evaluated",event_time=datetime.now(timezone.utc),entity_ids=(slug,),source="reflex.frontieror.local",provenance={"workflow_version":workflow["workflow_version"],"generator_version":GENERATOR_VERSION,"evaluator_version":EVALUATOR_VERSION,"candidate_sha256":candidates[slug]["library_sha256"],"instance_sha256":result["instance_sha256"]},payload=result,schema_ref="reflex.frontieror.evaluation@1")
        action=PolicyAction.RECORD if accepted else PolicyAction.INVESTIGATE
        decision=PolicyDecision(observation_id=event_id,action=action,reason="Schema-compatible local checker accepted the candidate." if accepted else "Candidate failed the local feasibility gate; inspect error evidence before another generated version.",policy_id=POLICY_ID,policy_version=POLICY_VERSION)
        evidence.append({"event":event.model_dump(mode="json"),"policy_decision":decision.model_dump(mode="json"),"hypothesis":{"statement":"The deterministic starter strategy returns a schema-compatible feasible solution on this synthetic case.","status":"supported" if accepted else "contradicted","supporting_evidence":[event_id] if accepted else [],"contradicting_evidence":[] if accepted else [event_id]}})
    ledger=EventStore(root/"evidence.duckdb")
    try: ledger.add_events([Event.model_validate(x["event"]) for x in evidence])
    finally: ledger.close()
    (root/"evidence.jsonl").write_text("".join(json.dumps(x,sort_keys=True)+"\n" for x in evidence),encoding="utf-8")
    report={"workflow":workflow,"platform":{"python":platform.python_version(),"system":platform.platform()},"claim_boundary":"Synthetic feasibility demonstration only; not a leaderboard result or challenge-verifier result.","problem_results":results,"summary":{"feasible":sum(x["status"]=="feasible" for x in results.values()),"total":len(results),"wall_seconds":round(sum(x["wall_seconds"] for x in results.values()),6)}}
    (root/"report.json").write_text(json.dumps(report,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    return report

