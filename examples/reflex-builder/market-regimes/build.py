"""Fit, calibrate, hold back, and replay real market minute-bar review windows."""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from math import log1p
from time import perf_counter

import numpy as np
from reflex.core import build_lens_package, load_lens_package
from reflex.core.models.events import NativeEvent, stable_id
from reflex.core.storage import EventStore, StateStore
from reflex.registry import FunctionRegistry
from reflex.runtime import ReactionRuntime
from reflex.review import build_lens_review_report
from reflex.review_html import render_lens_review_html

from market_lens import CANDIDATES, EVENT_TYPE, TARGET, bind
from market_source import (EUR, BTC, FEATURES, FEATURE_METADATA, START, SELECT, CALIBRATE, TEST, END,
                    read_bars, complete_hours, block, half_features)
from market_review_context import CONTEXT

GOAL = "Review completed market hours with unexpectedly high second-half realized price variability"
RATE = .02


def save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False)+"\n")


def _latencies(values):
    return {"median_ms": 1000*float(np.median(values)), "p95_ms": 1000*float(np.percentile(values,95)),
            "throughput_per_second": len(values)/sum(values), "observations": len(values)}


def _feature_timing(bars):
    # Same 30-minute contexts and exact formulas, independent measured
    # costs of baseline versus the extra level-two signature statistic.
    by_time = {bar.time:bar for bar in bars}
    contexts=[]
    from market_source import MINUTE
    for bar in bars:
        if bar.time.minute != 0:
            continue
        context=[by_time.get(bar.time+i*MINUTE) for i in range(30)]
        if all(v is not None for v in context):
            contexts.append(context)
        if len(contexts)>=500:
            break
    result = {}
    for signature in (False,True):
        elapsed=[]
        for context in contexts:
            start=perf_counter(); half_features(context,signature=signature); elapsed.append(perf_counter()-start)
        result["signature" if signature else "baseline"]=_latencies(elapsed)
    return result


def _predict_timing(package,rows):
    sample=rows[:500]
    # Candidate raw score cost excludes Python output events/ledger writes.
    elapsed=[]
    for row in sample:
        start=perf_counter(); package.candidate.score(package.model,[row]); elapsed.append(perf_counter()-start)
    return _latencies(elapsed)


def _write_predictions(path, rows, observations):
    fields=("series","window_start","window_end","observation_id",*FEATURES,"expected_rv_bps","score","threshold","is_anomaly","evidence_ids")
    with path.open("w",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader()
        for row,obs in zip(rows,observations,strict=True):
            v=obs.value
            writer.writerow({"series":row.subject,"window_start":row.window_start.isoformat(),"window_end":row.window_end.isoformat(),
                "observation_id":obs.observation_id,**row.feature_values,"expected_rv_bps":v["feature_references"][TARGET],
                "score":v["score"],"threshold":v["threshold"],"is_anomaly":v["is_anomaly"],
                "evidence_ids":json.dumps(row.supporting_event_ids)})


def market_comparisons(rows, observations):
    """Choose the most flagged window and a same-market, similar expectation comparator."""
    comparisons = {}
    for series in sorted({row.subject for row in rows}):
        records = [(row, obs) for row, obs in zip(rows, observations, strict=True) if row.subject == series]
        flagged = [(row, obs) for row, obs in records if obs.value["is_anomaly"]]
        unflagged = [(row, obs) for row, obs in records if not obs.value["is_anomaly"]]
        if not flagged or not unflagged:
            comparisons[series] = {"available": False, "reason": "both flag and nonflag required"}
            continue
        exemplar = max(flagged, key=lambda pair: pair[1].value["score"])
        expected = log1p(exemplar[1].value["feature_references"][TARGET])
        comparator = min(unflagged, key=lambda pair: abs(log1p(pair[1].value["feature_references"][TARGET])-expected))
        def describe(pair):
            row, obs = pair
            return {"start": row.window_start.isoformat(), "end": row.window_end.isoformat(),
                    "features": row.feature_values, "expected_rv_bps": obs.value["feature_references"][TARGET],
                    "score": obs.value["score"], "review_flag": obs.value["is_anomaly"],
                    "observation_id": obs.observation_id, "evidence_ids": row.supporting_event_ids}
        comparisons[series] = {"available": True, "flagged": describe(exemplar),
                               "unflagged": describe(comparator),
                               "comparison_rule": "same market, unflagged hour nearest flagged expected log variability"}
    return comparisons


def replay(out, rows, observations, *, limit=0):
    """Release held-back event windows in three batches; reopen stores each batch."""
    if limit:
        rows, observations = rows[:limit], observations[:limit]
    by_id={obs.observation_id:obs for obs in observations}
    events=[NativeEvent(event_id=stable_id(EVENT_TYPE,row.subject,row.window_start.isoformat(),row.supporting_event_ids[0]),
                event_type=EVENT_TYPE,event_time=row.window_end,entity_ids=(row.subject,),
                attributes={"window":row.model_dump(mode="json")},source="local-public-minute-bar-study") for row in rows]
    seen=set(); duplicate_count=0; latencies=[]; batches=[]
    checkpoint = None
    edges=tuple(round(i*len(events)/3) for i in range(4))
    for lo,hi in zip(edges,edges[1:]):
        if hi==lo:
            continue
        loaded=load_lens_package(out/"lens.json",CANDIDATES)
        registry=FunctionRegistry(); definition=bind(loaded,registry)
        store=EventStore(out/"replay-events.duckdb");state=StateStore(out/"replay-state.sqlite")
        try:
            runtime=ReactionRuntime(store,state,registry)
            checkpoint_key=f"market-replay:{loaded.version}"
            if state.get("operational",checkpoint_key)!=checkpoint:
                raise RuntimeError("last completed batch checkpoint did not survive store reopen")
            if checkpoint and not state.get("execution",f"run:{checkpoint['last_run_id']}"):
                raise RuntimeError("last persisted Reaction receipt did not survive store reopen")
            runs=[]
            for event in events[lo:hi]:
                start=perf_counter(); run=runtime.process(event,definition,replay=True);latencies.append(perf_counter()-start)
                if run.status!="succeeded" or len(run.emitted_event_ids)!=1:
                    raise RuntimeError(f"heldback Reaction failed: {run.errors}")
                seen.update(run.emitted_event_ids); runs.append(run)
            # Release an identical previously delivered source event again
            # across an actual store reopen; no duplicate derived observation.
            duplicate_id=None
            if lo>0:
                run=runtime.process(events[lo-1],definition,replay=True)
                if len(run.emitted_event_ids)!=1 or run.emitted_event_ids[0] not in seen:
                    raise RuntimeError("duplicate replay did not resolve existing observation")
                duplicate_count+=1; duplicate_id=run.run_id
            derived={event.event_id:event for event in store.events() if event.event_kind=="observation"}
            if set(derived)!=seen:
                raise RuntimeError("replay ledger contains missing or duplicate derived IDs")
            for key,event in derived.items():
                expected=by_id[key]
                if (event.payload["value"]["score"]!=expected.value["score"]
                    or event.payload["value"]["is_anomaly"]!=expected.value["is_anomaly"]
                    or event.parent_event_ids!=expected.supporting_event_ids):
                    raise RuntimeError("runtime and offline batch scoring disagree")
            flag_count=sum(bool(derived[run.emitted_event_ids[0]].payload["value"]["is_anomaly"]) for run in runs)
            new_reviews=[]
            for index,run in enumerate(runs,lo):
                value=derived[run.emitted_event_ids[0]].payload["value"]
                if value["is_anomaly"]:
                    row=rows[index]
                    new_reviews.append({"label": f"{row.subject}: {row.window_start.isoformat()}",
                        "reason": f"{row.feature_values[TARGET]:.2f} bp observed vs {value['feature_references'][TARGET]:.2f} bp expected",
                        "observation_id":run.emitted_event_ids[0]})
            cumulative_flags=sum(bool(event.payload["value"]["is_anomaly"]) for event in derived.values())
            checkpoint={"released_through":hi,"last_run_id":runs[-1].run_id,
                        "last_trigger_id":runs[-1].trigger_event_id,
                        "last_window_end":rows[hi-1].window_end.isoformat(),
                        "observations":len(seen),"cumulative_flags":cumulative_flags}
            state.set("operational",checkpoint_key,checkpoint,"completed historical source replay batch")
            batches.append({"released":hi-lo,"successful_receipts":len(runs),
                            "review_flags":flag_count,"record_only":len(runs)-flag_count,
                            "cumulative_observations":len(seen),"cumulative_flags":cumulative_flags,
                            "reopened_previous_checkpoint":lo>0,"duplicate_run_id":duplicate_id,
                            "first_run_id":runs[0].run_id,"last_run_id":runs[-1].run_id,
                            "first_window":rows[lo].window_start.isoformat(),"last_window":rows[hi-1].window_end.isoformat(),
                            "checkpoint":checkpoint,"new_reviews":new_reviews})
        finally:
            state.close();store.close()
    if seen!=set(by_id):
        raise RuntimeError("heldback runtime ledger does not cover released slice")
    return {"released_windows":len(events),"observations":len(seen),"review_flags":sum(bool(o.value["is_anomaly"]) for o in observations),
            "duplicate_releases":duplicate_count,"batch_reaction_agreement":True,"batches":batches,
            "runtime_llm_calls":0,"external_actions":0,"mode":"historical replay through registered Reaction; not live intake",
            "runtime_latency":_latencies(latencies)}


def ontology_result(profiles):
    """Observed mapping decisions, not an invented AI-generated ontology."""
    eur,btc=profiles
    return {
        "source":"Two local historical public minute-bar CSVs (EUR/USD and BTC/USDT)",
        "facts":[
            {"label":"EUR input rows read","value":f"{eur['source_data_rows']:,}"},
            {"label":"BTC input rows read","value":f"{btc['source_data_rows']:,}"},
            {"label":"EUR valid selected Close records","value":f"{eur['usable_selected_rows']:,}"},
            {"label":"BTC valid selected Close records","value":f"{btc['usable_selected_rows']:,}"},
            {"label":"EUR declared OHLC violations","value":f"{eur['declared_ohlc_order_violation_rows']:,}"},
            {"label":"EUR incomplete hours excluded","value":str(eur['incomplete_hours_excluded'])},
            {"label":"BTC incomplete hours excluded","value":str(btc['incomplete_hours_excluded'])},
            {"label":"Eligible complete-hour windows","value":f"{sum(p['complete_review_windows'] for p in profiles):,}"},
        ],
        "mappings":[
            {"source":"EUR Date + Time", "meaning":"Source-clock minute label",
             "relationship":"Orders minute bars; no asserted UTC synchronization",
             "status":"Timezone unresolved; ordering only"},
            {"source":"BTC unix + date", "meaning":"UTC minute label",
             "relationship":"Epoch milliseconds verified against text timestamp",
             "status":"Validated"},
            {"source":"EUR column 6 Close; BTC close", "meaning":"Positive finite minute close",
             "relationship":"60 unique successive minutes form a completed market hour",
             "status":"Accepted Close-only"},
            {"source":"EUR High / Low / Open", "meaning":"Declared OHLC ordering inconsistent",
             "relationship":"Not mapped to features; alternative positional validity is diagnostic only",
             "status":"Abstain"},
            {"source":"File SHA-256 + series + minute label", "meaning":"Raw source evidence identity",
             "relationship":"Each observation retains 60 minute IDs, no minute reuse",
             "status":"Validated"},
            {"source":"Completed hour", "meaning":"One market observation with prior context and later realized variability",
             "relationship":"Market-specific reference; assess only once complete; no cross-market join",
             "status":"Accepted"},
        ],
        "derived_features":[{"label":f["label"],"recipe":f["source_recipe"],"unit":f["unit"]} for f in FEATURE_METADATA],
        "limitations":"Deterministic observed profile and explicit semantic mapping, not an LLM inference. Unknown EUR timezone/OHLC semantics cannot be repaired by guessing. Missing or closed hours are not zero returns. No volume or cross-market synchronization.",
    }


def bau_result(receipts):
    return {
        "description":"Recorded historical replay, not live: completed normalized source hours arrive in three separate releases. The same fitted lens and registered Reaction run with no model calls. Close and reopen local stores between releases, verify the previous checkpoint and persisted receipt, and repeat one already-processed event.",
        "completed_label":"Scored market hours",
        "batches":[{"label":f"Release {i+1}", "source_records":batch["released"],
                    "completed_cases":batch["cumulative_observations"], "open_cases":0,
                    "reviews":batch["cumulative_flags"],"cursor":batch["checkpoint"]["released_through"],
                    "decision_cursor":batch["cumulative_observations"],
                    "note":f"{batch['successful_receipts']} successful new receipts; {batch['review_flags']} new review flags, {batch['record_only']} record-only. " +
                    ("Prior state reopened and checkpoint verified; one duplicate suppressed." if batch["reopened_previous_checkpoint"] else "Initial saved package and stores."),
                    "new_reviews":batch["new_reviews"]} for i,batch in enumerate(receipts["batches"])],
        "batch_match":receipts["batch_reaction_agreement"],
        "runtime_model_calls":receipts["runtime_llm_calls"],
        "external_actions":bool(receipts["external_actions"]),
        "limitations":"Source records are released completed-hour events (each contains 60 minute identifiers); rows, flags and cursor values are cumulative except new releases, new receipts and new review flags. This is a local historical BAU rehearsal, not a continuously running live market listener. Review flags are not human verdicts; no investigations or external actions executed.",
    }


def build(eurusd,btc,out,*,runtime_limit=0):
    out.mkdir(parents=True,exist_ok=False)
    rows=[]; profiles=[]; feature_costs={}
    for path,series in ((eurusd,EUR),(btc,BTC)):
        bars, profile=read_bars(path,series)
        start=perf_counter(); windows,coverage=complete_hours(bars,series); profile["seconds_feature_build"]=perf_counter()-start
        profiles.append(dict(profile,**coverage)); feature_costs[series]=_feature_timing(bars); rows.extend(windows)
    rows.sort(key=lambda row:(row.window_end,row.subject))
    partitions={name:[row for row in rows if block(row.window_start)==name]
                for name in ("fit","selection","calibration","heldback")}
    if any(not part or len({row.subject for row in part})!=2 for part in partitions.values()):
        raise ValueError("both markets need supported observations in every predeclared partition")
    all_ids=[event_id for row in rows for event_id in row.supporting_event_ids]
    if len(set(all_ids))!=len(all_ids):
        raise ValueError("observation windows reuse source minute evidence")
    source_fingerprint=sha256(json.dumps({"sources":[(p["series"],p["source_sha256"]) for p in profiles],
        "interval":[START.isoformat(),END.isoformat()],"mapping":"close-only-complete-hour-v1"},sort_keys=True).encode()).hexdigest()
    save(out/"source-profile.json",{"sources":profiles,"source_fingerprint":source_fingerprint})
    args=dict(fit_rows=partitions["fit"],selection_rows=partitions["selection"],calibration_rows=partitions["calibration"],
              goal=GOAL,calibration_rate=RATE,feature_metadata=FEATURE_METADATA,source_fingerprint=source_fingerprint)
    selected=build_lens_package(candidates=CANDIDATES,**args); selected.save(out/"lens.json")
    selected=load_lens_package(out/"lens.json",CANDIDATES)
    # Freeze *all* comparison artifacts before opening the held-back score path.
    comparisons=[]
    for candidate in CANDIDATES:
        start=perf_counter(); package=build_lens_package(candidates=(candidate,),**args)
        elapsed=perf_counter()-start; path=out/f"candidate-{candidate.version}.json";package.save(path)
        comparisons.append((load_lens_package(path,CANDIDATES),elapsed))
    held=partitions["heldback"]
    observations=selected.score(held);_write_predictions(out/"heldback-scores.csv",held,observations)
    result=[]
    for package,elapsed in comparisons:
        pred=package.score(held)
        _write_predictions(out/f"heldback-{package.candidate.version}.csv",held,pred)
        # No independent anomaly truth exists. This is a predictive-loss
        # diagnostic of the same observed second-half variability only.
        candidate=package.candidate
        result.append({"candidate":candidate.version,"selection_penalized_log_mae":package.manifest["selection_loss"],
            "selection_penalty_factor":candidate.penalty,
            "selection_unpenalized_log_mae":package.manifest["selection_loss"]/candidate.penalty,
            "heldback_balanced_log_mae":candidate.prediction_loss(package.model,held),
            "heldback_log_mae_by_market":{series:candidate.prediction_loss(package.model,[r for r in held if r.subject==series]) for series in (EUR,BTC)},
            "calibration_flags":package.manifest["calibration_alert_count"],"calibration_rows":package.manifest["calibration_row_count"],
            "heldback_flags":sum(bool(o.value["is_anomaly"]) for o in pred),"heldback_rows":len(pred),
            "heldback_flags_by_market":{series:sum(bool(o.value["is_anomaly"]) for o in pred if o.subject==series) for series in (EUR,BTC)},
            "build_calibration_seconds":elapsed,"raw_score_latency":_predict_timing(package,held),
            "model_bytes":(out/f"candidate-{candidate.version}.json").stat().st_size})
    replay_result=replay(out,held,observations,limit=runtime_limit)
    save(out/"runtime-replay.json",replay_result)
    report=build_lens_review_report(selected,observations)
    report["limitations"]=[*report.get("limitations",[]),"No independent anomaly labels; no precision/recall or future forecast/trading claim.",
        "EUR source clock timezone unverified; declared OHLC order inconsistent, Close only used. No cross-market synchronization.",
        "Incomplete hours, gaps, duplicate and invalid bars are abstentions, not synthetic low-volatility data.",
        "No human reviewer has assessed usefulness; usability acceptance remains pending."]
    report["fit_diagnostics"]["candidate_comparison_and_cost"] = result
    report["fit_diagnostics"]["feature_extraction_cost"] = feature_costs
    report["fit_diagnostics"]["source_profile"] = profiles
    report["fit_diagnostics"]["runtime_replay"] = replay_result
    representative = market_comparisons(held,observations)
    report["fit_diagnostics"]["representative_market_comparisons"] = representative
    report["ontology"] = ontology_result(profiles)
    report["bau"] = bau_result(replay_result)
    report["fit_diagnostics"]["ontology"] = report["ontology"]
    report["fit_diagnostics"]["bau"] = report["bau"]
    save(out/"review-report.json",report)
    context=CONTEXT
    if selected.candidate.version=="median-v1":
        context=replace(context,normal_explanation="REFLEX learns separate historical EUR/USD and BTC/USDT typical variability. It compares completed second half-hours with each market's historical median; variability is shown in basis points (100 bp = 1%).")
    (out/"review-dashboard.html").write_text(render_lens_review_html(report,context=context),encoding="utf-8")
    summary={"selected_candidate":selected.manifest["candidate_ref"],"lens_version":selected.version,
         "source_fingerprint":source_fingerprint,"candidate_comparison":result,"feature_extraction_cost":feature_costs,
         "partitions":{name:{"rows":len(part),"by_market":dict(Counter(row.subject for row in part)),
             "first":part[0].window_start.isoformat(),"last":part[-1].window_end.isoformat()} for name,part in partitions.items()},
         "date_partition_policy":"split at whole source-calendar hour boundaries; no raw minute ID reused",
         "threshold":selected.threshold,"calibration":report["calibration"],"heldback":report["replay"],
         "runtime":replay_result,"label_status":"unlabeled variability review; predictive loss diagnostic, not anomaly truth",
         "human_verdict":"not yet tested", "representative_market_comparisons": representative}
    save(out/"summary.json",summary)
    semantics = (Path(__file__).parent/"SEMANTICS.md").read_text(encoding="utf-8")
    (out/"lens-semantics.md").write_text(
        f"# Fitted lens record\n\nVersion: `{selected.version}`  \nCandidate: `{selected.candidate.version}`  \n"
        f"Source fingerprint: `{source_fingerprint}`  \nReview cutoff: `{selected.threshold:.16g}` (strict greater-than)  \n"
        "Human review: pending. No external actions.\n\n" + semantics, encoding="utf-8")
    print(json.dumps({"selected":summary["selected_candidate"],"partitions":summary["partitions"],
        "calibration":summary["calibration"],"heldback":summary["heldback"],"runtime":replay_result},indent=2))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--eurusd",type=Path,required=True);parser.add_argument("--btc",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True);parser.add_argument("--runtime-limit",type=int,default=0)
    args=parser.parse_args()
    if args.runtime_limit<0:parser.error("runtime-limit must be nonnegative (0=all)")
    build(args.eurusd,args.btc,args.out,runtime_limit=args.runtime_limit)
