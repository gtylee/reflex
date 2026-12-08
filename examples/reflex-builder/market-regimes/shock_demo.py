"""Historical realized-volatility shock and persistence demo, no live trading."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
from hashlib import sha256
from html import escape
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np
from reflex.contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from reflex.core import build_lens_package, load_lens_package
from reflex.core.models.events import NativeEvent
from reflex.core.models.features import EventWindowFeatures
from reflex.core.storage import EventStore, StateStore
from reflex.registry import FunctionRegistry, FunctionSpec
from reflex.runtime import ReactionRuntime
from reflex.review import build_lens_review_report
from reflex.review_html import FeaturePresentation, ReviewDisplayContext, render_lens_review_html
from reflex.review_technical import TechnicalReviewContext
from reflex.review_presentation import ReviewSummary

from market_regime_build import save, ontology_result
from market_source import EUR,BTC,START,END,TEST,HOUR,read_bars,block
from market_shock import (FEATURES,METADATA,OBSERVED,REFERENCE,Z,EWMA,CUSUM,RATE,EVENT_TYPE,LENS_ID,
                          CANDIDATES,Rolling,hours_from_bars,incidents)

GOAL="Review realized high-variability shocks and sustained elevated volatility in completed market hours"
PRIMARY="ewma-v1"  # Chosen ex ante for persistence, not optimized on unlabeled heldback data.


def _binding(package):
    def observe(event,_state):
        row=EventWindowFeatures.model_validate(event.attributes["window"])
        if row.window_end!=event.event_time or row.subject!=event.entity_ids[0]:
            raise ValueError("source hour and feature timestamps disagree")
        if row.event_count!=60 or len(set(row.supporting_event_ids))!=60:
            raise ValueError("invalid minute evidence")
        return [package.score([row])[0].as_event()]
    ref=FunctionRef(function_id=LENS_ID,version=package.version,kind="lens")
    registry=FunctionRegistry()
    registry.register_many([FunctionSpec(ref,observe)])
    return registry,ReactionDefinition(reaction_id=LENS_ID,version=package.version,subscriptions=(EVENT_TYPE,),
                                     nodes=(ReactionNode(node_id="score",function=ref),))


def _runtime_replay(out, raw_hours, rows, expected, before, *, package):
    """Release actual 60-minute slices incrementally, not precomputed heldback scores."""
    expected_by_key={(row.subject,row.window_start):(row,obs) for row,obs in zip(rows,expected,strict=True)}
    seen={}; elapsed=[]; checkpoint=None; batches=[]; emitted=[]; rows_seen=[]
    edges=[round(i*len(raw_hours)/3) for i in range(4)]
    for lo,hi in zip(edges,edges[1:]):
        loaded=load_lens_package(out/"lens.json",CANDIDATES)
        if loaded.version!=package.version:raise RuntimeError("persisted package version drift")
        registry,definition=_binding(loaded)
        state=StateStore(out/"shock-state.sqlite");events=EventStore(out/"shock-events.duckdb")
        try:
            saved=state.get("operational","shock-checkpoint")
            if saved!=checkpoint:raise RuntimeError("source cursor did not survive restart")
            rolling=Rolling(before if checkpoint is None else checkpoint["rolling"])
            runtime=ReactionRuntime(events,state,registry)
            new_flags=[];new_count=0; abstained=0
            for series,source_bars in raw_hours[lo:hi]:
                start=perf_counter()
                hour=hours_from_bars(source_bars,series)[0]
                row,lineage=rolling.step(hour)
                key=(hour.series,hour.start)
                if row is None:
                    if key in expected_by_key:raise RuntimeError("unexpected rolling abstention")
                    abstained+=1;continue
                baseline,obs=expected_by_key[key]
                if row!=baseline:raise RuntimeError("incremental raw-to-feature mismatch")
                event=NativeEvent(event_id=hour.identity,event_type=EVENT_TYPE,event_time=row.window_end,
                    entity_ids=(row.subject,),attributes={"window":row.model_dump(mode="json"),"past_reference":lineage},
                    source="recorded complete historical minute-bar release")
                run=runtime.process(event,definition,replay=True)
                elapsed.append(perf_counter()-start)
                if run.status!="succeeded" or run.emitted_event_ids!=(obs.observation_id,):
                    raise RuntimeError("unexpected Reaction receipt")
                seen[run.emitted_event_ids[0]]=obs;rows_seen.append(row);emitted.append(obs);new_count+=1
                if obs.value["is_anomaly"]:
                    new_flags.append({"label":f"{row.subject} {row.window_start.isoformat()}",
                        "reason":f"{row.feature_values[OBSERVED]:.1f} bp vs typical {row.feature_values[REFERENCE]:.1f} bp; smoothed excess {obs.value['score']:.2f}"})
            derived={event.event_id:event for event in events.events() if event.event_kind=="observation"}
            if set(derived)!=set(seen):raise RuntimeError("persisted observation ID set mismatch")
            for key,event in derived.items():
                expected_obs=seen[key]
                if (event.payload["value"]["score"]!=expected_obs.value["score"]
                    or event.payload["value"]["is_anomaly"]!=expected_obs.value["is_anomaly"]
                    or event.parent_event_ids!=expected_obs.supporting_event_ids):
                    raise RuntimeError("persisted score/evidence mismatch")
            prefix_incidents=incidents(rows_seen,emitted)
            checkpoint={"released":hi,"assessed":len(seen),"rolling":rolling.snapshot(),
                        "review_flags":sum(o.value["is_anomaly"] for o in seen.values()),"incidents":len(prefix_incidents)}
            state.set("operational","shock-checkpoint",checkpoint,"persist raw-to-window release cursor and rolling state")
            batches.append({"label":f"Release {len(batches)+1}","source_records":hi-lo,
                "completed_cases":len(seen),"open_cases":0,"reviews":checkpoint["review_flags"],
                "cursor":hi,"decision_cursor":len(seen),"new_reviews":new_flags,
                "note":f"{60*(hi-lo):,} minute records in released complete-hour slices; {new_count} assessed, {abstained} abstained. "
                    f"{'Previous rolling state and cursor restored.' if lo else 'Initial state includes only earlier fit/calibration source hours.'} "
                    f"{len(prefix_incidents)} incident starts in the assessed prefix (including still open)."})
        finally:
            events.close();state.close()
    if set(seen)!={o.observation_id for o in expected}:raise RuntimeError("heldback observations incomplete")
    if incidents(rows_seen,emitted)!=incidents(rows,expected):raise RuntimeError("incident prefix result mismatch")
    return {"description":"Actual recorded raw-to-window rehearsal: release 60 real historical minute closes per completed hour in three batches, derive RV and causal prior reference incrementally, run the frozen Reaction, and persist/reopen rolling state and cursor. Not a live listener.",
            "observation_grain":"window","completed_label":"Assessed market hours","batches":batches,
            "batch_match":True,"runtime_model_calls":0,"external_actions":False,
            "latency_median_ms":1000*median(elapsed),
            "limitations":"Only complete source-hour raw-minute slices released; missing hours are explicit gaps. Incident policy recomputed on each available prefix, no future windows. This is a historical replay rather than continuous market consumption. No simulated human verdicts."}


def _comparison(packages,held):
    comparisons=[]; observations={}
    for package,elapsed in packages:
        started=perf_counter()
        scored=package.score(held)
        runtime=perf_counter()-started
        candidate=package.candidate.version
        episodes=incidents(held,scored)
        observations[candidate]=scored
        comparisons.append({"candidate":candidate,"threshold":package.threshold,
            "selection_rate_drift":package.manifest["selection_loss"],
            "calibration_flags":package.manifest["calibration_alert_count"],
            "calibration_rows":package.manifest["calibration_row_count"],
            "heldback_flags":sum(o.value["is_anomaly"] for o in scored),"heldback_rows":len(scored),
            "incidents":len(episodes),"sustained_incidents":sum(e["sustained"] for e in episodes),
            "recovered_incidents":sum(e["end_reason"]=="two consecutive assessed nonflags" for e in episodes),
            "censored_incidents":sum(e["end_reason"]!="two consecutive assessed nonflags" for e in episodes),
            "distinct_heldback_flags_by_market":{s:sum(o.value["is_anomaly"] for o in scored if o.subject==s) for s in (EUR,BTC)},
            "build_ms":1000*elapsed,"package_score_us_per_hour":1e6*runtime/len(held),"episodes":episodes})
    return comparisons,observations


def _chart(rows,observations,episodes):
    """A genuine observed BTC episode, not a synthetic or optimized chart."""
    candidates=[e for e in episodes if e["series"]==BTC and e["sustained"] and e["end_reason"]=="two consecutive assessed nonflags"]
    if not candidates:candidates=[e for e in episodes if e["series"]==BTC]
    if not candidates:return None
    example=max(candidates,key=lambda e:e["peak_ratio"])
    pair=[(r,o) for r,o in zip(rows,observations,strict=True) if r.subject==BTC]
    onset=datetime.fromisoformat(example["onset"]);end=datetime.fromisoformat(example["end"])
    # Select actual observed contiguous hours around the incident. Clip
    # to a small chart and mark the exact shown timestamp span.
    i=next(i for i,(r,_) in enumerate(pair) if r.window_start==onset)
    j=next(i for i,(r,_) in enumerate(pair) if r.window_start==end)
    selected=pair[max(0,i-8):min(len(pair),j+9)]
    return {"incident":example,"points":[{"start":r.window_start.isoformat(),"observed":r.feature_values[OBSERVED],
        "typical":r.feature_values[REFERENCE],"score":o.value["score"],"flag":o.value["is_anomaly"],
        "observation_id":o.observation_id} for r,o in selected]}


def enrich(report):
    """Visible temporal scope, workload proxy and observed incident evidence."""
    comparison=report["shock_comparison"]
    primary=next(c for c in comparison if c["candidate"]==PRIMARY)
    report["temporal_contract"]={
        "summary":"A completed-hour review; every score uses information available by that hour's end.",
        "fields":[{"label":"Observation window","value":"60 complete successive minutes; 59 within-hour close returns"},
                  {"label":"Available to score","value":"Final minute label + 1 minute; hour-end decision"},
                  {"label":"Past-only history","value":"Previous 48 eligible hours, at most seven source-calendar days; current hour excluded"},
                  {"label":"Gaps and abstention","value":"No interpolation; insufficient or zero-spread history abstains; EWMA and CUSUM reset"},
                  {"label":"Timezones","value":"BTC epoch/text verified UTC; EUR source clock unresolved"},
                  {"label":"Policy","value":"First flag starts episode; second flag establishes sustained; two consecutive assessed nonflags close"}],
        "limitations":"No cross-market synchronization, seasonal FX inference or future data. Lost observations censor recovery instead of proving normalization."}
    report["workload_summary"]={
        "eligible":primary["heldback_rows"], "eligible_unit":"assessed market hours",
        "point_flags":primary["heldback_flags"], "incident_count":primary["incidents"],
        "incident_unit":"review episode" if primary["incidents"]==1 else "review episodes",
    }
    report["incident_summary"]={
        "summary":"Review workload measured from the same held-back hours. Not the number of proven economic incidents.",
        "metrics":[{"label":"Primary flagged hours","value":primary["heldback_flags"]},
                   {"label":"Distinct primary review incidents","value":primary["incidents"]},
                   {"label":"Sustained incidents","value":primary["sustained_incidents"]},
                   {"label":"Observed policy recovery","value":primary["recovered_incidents"]},
                   {"label":"Gap/right-edge censored","value":primary["censored_incidents"]}],
        "limitations":"The primary EWMA and comparison MAD/CUSUM policies are deterministic and staged. No independent regime truth or human acceptance."}
    names={"rolling-mad-v1":"Instantaneous rolling MAD","ewma-v1":"EWMA persistence","cusum-v1":"CUSUM persistence"}
    report["candidate_diagnostics"]={
        "summary":"Identical source folds. Selection proxy = absolute rate deviation from the 2% nominal review preference using the fit-period cutoff; not accuracy. Each candidate has independent frozen calibration. The EWMA was chosen as the primary persistence demonstration, not a proven winner.",
        "rows":[{"label":names[c["candidate"]],"selection_proxy":f"{100*c['selection_rate_drift']:.3f} percentage points",
                 "calibration_reviews":c["calibration_flags"],"heldback_reviews":c["heldback_flags"],
                 "fit_seconds":c["build_ms"]/1000,"score_ms_per_case":c["package_score_us_per_hour"]/1000,
                 "note":f"Cutoff {c['threshold']:.5f}; {c['incidents']} incidents / {c['sustained_incidents']} sustained. No labels."}
                for c in comparison]}
    report["bau"]["observation_grain"]="window"
    return report


def _extension(report):
    esc=lambda s:escape(str(s),quote=True)
    chart=report["shock_chart"];comparison=report["shock_comparison"]
    names={"rolling-mad-v1":"Hourly shock (rolling MAD)","ewma-v1":"Smoothed excess (EWMA)","cusum-v1":"Accumulated excess (CUSUM)"}
    table="".join(
        f'<div style="border:1px solid #d8e2e9;border-radius:8px;padding:12px;margin:8px 0">'
        f'<h3>{esc(names[x["candidate"]])}</h3>'
        f'<p><b>{x["heldback_flags"]} flagged hours</b> · {x["incidents"]} incident(s) · {x["sustained_incidents"]} sustained</p>'
        f'<p class="note">Frozen cutoff {x["threshold"]:.4f}; calibration {x["calibration_flags"]}/{x["calibration_rows"]}; '
        f'measured package scoring {x["package_score_us_per_hour"]:.1f} µs/hour.</p></div>'
        for x in comparison)
    methods=("<section><details><summary>Compare the three monitoring methods</summary>"
          "<h2>Which detector produces a manageable review queue?</h2>"
          "<p>Each candidate sees the same past-only rolling reference and separate time folds. "
          "A shock score responds immediately; smoothed or cumulative scores retain evidence of persistent elevation. "
          "Each has a separately calibrated 2% target. We stage EWMA because the task explicitly asks about persistence, "
          "not because it has been proven more accurate. No independent labels exist.</p>"
          +table+"<p class='note'>Measured fitted package scoring, on this machine; excludes source extraction and durable writes. "
          "An incident starts on a flagged hour, is called sustained after its second flag, and recovers only after two consecutive assessed nonflags. "
          "Missing hours censor recovery, not quiet returns. Counts are workload, not accuracy.</p>")
    html=""
    if chart:
        pts=chart["points"];episode=chart["incident"]
        # Onset comparison is derived from actual independent candidate episodes.
        instant=next(c for c in comparison if c["candidate"]=="rolling-mad-v1")
        matched=next((e for e in instant["episodes"] if e["series"]==episode["series"]
            and e["onset"]<=episode["end"] and e["end"]>=episode["onset"]),None)
        if matched:
            delay=(datetime.fromisoformat(episode["onset"])-datetime.fromisoformat(matched["onset"])).total_seconds()/3600
            methods+=("<h3>Immediate shock or delayed persistence?</h3>"
                f"<p>The same observed episode appeared in the instantaneous detector at <b>{esc(matched['onset'])}</b> "
                f"and the EWMA at <b>{esc(episode['onset'])}</b> (hour-start labels, decisions available at the hour end). "
                f"EWMA minus MAD onset difference: {delay:+.0f} hours. This is an observed timing trade-off, not evidence "
                "that one detects the truth better. Retain instantaneous MAD as the cheap immediate-review baseline; stage smoothed persistence separately for human review.</p>")
        first=datetime.fromisoformat(pts[0]["start"]);last=datetime.fromisoformat(pts[-1]["start"])
        width,height=350,220; span=max(1.,(last-first).total_seconds())
        ymax=max(p[key] for p in pts for key in ("observed","typical"))*1.08
        xpos=lambda point:36+(width-45)*(datetime.fromisoformat(point["start"])-first).total_seconds()/span
        ypos=lambda value:height-32-(height-48)*value/ymax
        def lines(key,color):
            # Segment at time gaps rather than falsely join missing data.
            chunks=[];chunk=[]
            for p in pts:
                if chunk and datetime.fromisoformat(p["start"])-datetime.fromisoformat(chunk[-1]["start"])!=HOUR:
                    chunks.append(chunk);chunk=[]
                chunk.append(p)
            if chunk:chunks.append(chunk)
            return "".join(f'<polyline fill="none" stroke="{color}" stroke-width="2" points="'+
                           " ".join(f"{xpos(p):.2f},{ypos(p[key]):.2f}" for p in chunk)+'"/>' for chunk in chunks)
        dots="".join(f'<circle cx="{xpos(p):.2f}" cy="{ypos(p["observed"]):.2f}" r="3.5" fill="#a8422b"/>' for p in pts if p["flag"])
        rows="".join(f"<tr><td>{esc(p['start'][5:16].replace('T',' '))}</td><td>{p['observed']:.1f}</td><td>{p['typical']:.1f}</td><td>{p['score']:.2f}</td><td>{'Yes' if p['flag'] else 'No'}</td></tr>" for p in pts)
        onset=datetime.fromisoformat(episode["onset"])
        close=datetime.fromisoformat(episode["end"])+HOUR
        outcome=("two assessed hours without flags closed the review" if episode["end_reason"]=="two consecutive assessed nonflags"
                 else "recovery not observed")
        html+=('<section id="market-shock-chart"><h2>What happened in the recorded episode?</h2>'
            f"<p><b>{esc(episode['series'])} · {esc(onset.strftime('%d %b %Y, %H:%M'))} to "
            f"{esc(close.strftime('%H:%M') if close.date()==onset.date() else close.strftime('%d %b, %H:%M'))}</b></p>"
            '<p class="note"><span style="color:#167d83">● Observed variability</span> &nbsp; <span style="color:#536577">● Prior rolling reference</span> &nbsp; <span style="color:#a8422b">● Review flag</span></p>'
            f'<svg role="img" aria-label="Actual BTC hourly variability and past rolling reference across the recorded incident, with flagged dots" viewBox="0 0 {width} {height}" style="width:100%;background:#f5f8fa;border-radius:8px">'
            f'<path d="M36 16V{height-32}H{width-9}" fill="none" stroke="#a7b6be"/>'
            f'<text x="5" y="17" font-size="10">{ymax:.0f}</text><text x="5" y="{height-31}" font-size="10">0</text><text x="5" y="36" font-size="10">bp</text>'
            +lines("observed","#167d83")+lines("typical","#536577")+dots
            +f'<text x="36" y="{height-12}" font-size="9">{esc(pts[0]["start"][5:16].replace("T"," "))}</text>'
            +f'<text text-anchor="end" x="{width-9}" y="{height-12}" font-size="9">{esc(pts[-1]["start"][5:16].replace("T"," "))} UTC</text></svg>'
            f"<p>{episode['flags']} flagged hours; {esc(outcome)}. "
            "Each decision was available only after its hour completed (hour-start to last observed hour-end shown above).</p>"
            f"<p>Peak hour variability <b>{episode['peak_rv_bps']:.1f} bp</b> "
            f"(up to {episode['peak_ratio']:.1f}× its recent reference). "
            "100 bp = 1 percentage point of variability, not a change in the closing price.</p>"
            '<details><summary>Exact chart values (hour start UTC)</summary><div style="overflow:auto"><table style="font-size:.85rem"><thead><tr><th>Hour</th><th>Observed bp</th><th>Typical bp</th><th>Score</th><th>Flag</th></tr></thead><tbody>'
            +rows+'</tbody></table></div></details></section>')
    return html+methods+"</details></section>"


def _display(report):
    primary=next(c for c in report["shock_comparison"] if c["candidate"]==PRIMARY)
    incident=(report.get("shock_chart") or {}).get("incident")
    sustained=primary["sustained_incidents"]
    findings=f'{sustained} sustained review episode{"s" if sustained!=1 else ""}; {primary["heldback_flags"]} flagged hours.'
    example=(f'{incident["series"]}: peak {incident["peak_rv_bps"]:.1f} bp '
             f'(up to {incident["peak_ratio"]:.1f}× its recent reference).') if incident else ""
    summary=ReviewSummary(
        purpose="Check completed BTC/USDT and EUR/USD hours for repeated unusually large price swings.",
        finding=findings,
        normal="Compared with the previous 48 eligible completed hours.", example=example,
        action="Check price path, minute-data coverage and relevant news.",
        limit="Historical review only: no prediction, trading or known regime labels.",
    )
    return ReviewDisplayContext(title="When did unusually large price swings persist?",
        purpose="Review completed BTC/USDT and EUR/USD hours for swings that stayed above their own recent level.",
        item_plural="completed market hours",item_singular="market hour",
        review_intent="regime_review",reference_kind="historical",quick_summary=summary,
        group_labels={EUR:"EUR/USD (source clock)",BTC:"BTC/USDT (UTC)"},
        material_finding=findings+" "+example,
        normal_explanation="Reference: the previous 48 eligible completed hours.",
        reviewer_action="Check the price path, data coverage and relevant news.",
        caveat="Historical review only, not a forecast or trading signal. No known regime labels.",
        group_explanation="Separate market histories normalize scale; pooled review cutoffs need not give equal rates.",
        group_investigation="Check session gaps, changing volatility environments and record coverage before changing thresholds.",
        features={OBSERVED:FeaturePresentation("Observed price variability","Check data coverage and the market path.",
                                               label="Within-hour variability",display_unit="bp"),
                  Z:FeaturePresentation("Immediate large price swing","Inspect observed versus typical bp.",
                                        label="Immediate price variability",comparison_kind="score_only",comparison_feature=OBSERVED),
                  EWMA:FeaturePresentation("Repeated large price swings","Inspect recent and current variability; review the episode.",
                                            label="Persistent price variability",comparison_kind="score_only",comparison_feature=OBSERVED),
                  CUSUM:FeaturePresentation("Accumulated large price swings","Inspect accumulated evidence and gap resets.",
                                             label="Accumulated price variability",comparison_kind="score_only",comparison_feature=OBSERVED)},
        technical=TechnicalReviewContext(
            source_explanation="Only complete hours (60 positive finite minute closes) are eligible. Compute 59 within-hour log price increments; no returns across gaps. No cross-market clock joins.",
            split_explanation="Same locked source-calendar fit/selection/calibration/heldback blocks as the half-hour study. Previous 48 eligible hours supply an adaptive past-only reference; first 48 per market wash in. The earlier data can seed holdout state; never use later hours.",
            candidate_labels={f"{LENS_ID}@{x.version}":x.version for x in CANDIDATES},
            candidate_comparison="Stage three fixed detectors independently. The recorded selection loss is absolute review-rate deviation from the 2% preference when using the training cutoff on the selection block; it is a workload stability diagnostic, not anomaly accuracy. Stage EWMA for a persistence purpose, not a claim it wins. The comparison table gives all heldback candidates.",
            grouping_explanation="Separate causal rolling histories for EUR and BTC. EUR timezone not verified; no seasonal hour labels or cross-market alignment.",
            scaling_explanation="Median of past log1p(RV) centers the reference; scale = 1.4826 times median absolute deviation of those same prior values. Zero spread, insufficient history or invalid hours abstain. Persistence resets across gaps.",
            score_explanation="Signed z = (log1p(current hourly RV) − past median log RV) / past robust scale. Instantaneous score=max(0,z). EWMA = 0.35*max(0,z)+0.65*previous EWMA. CUSUM=max(0,previous CUSUM+z−0.5). The displayed score is the actual candidate statistic, not a probability.",
            cutoff_explanation="Set separate 98th-percentile higher-order-statistic cutoff on frozen candidate calibration scores; strict greater-than flags. Onset and recovery use a separate deterministic incident policy. The runtime release recalculates rolling features from raw minute slices, persisting prior state.",
            limitations="Rates and durations are observed workload diagnostics on one unlabeled historical split. No claim of accurate economic-regime recognition or predictive investment performance. Missing hours censor recovery.",
            feedback_explanation="Human review remains pending; stage candidate versions for review instead of automatic approval or external actions."
        ))


def build_shocks(eurusd,btc,out):
    out.mkdir(parents=True,exist_ok=False)
    all_hours=[];raw_by_key={};profiles=[]
    feature_start=perf_counter()
    for path,series in ((eurusd,EUR),(btc,BTC)):
        bars,profile=read_bars(path,series)
        hours=hours_from_bars(bars,series)
        grouped={}
        for bar in bars:
            at=bar.time.replace(minute=0,second=0,microsecond=0)
            if at>=TEST:grouped.setdefault(at,[]).append(bar)
        for hour in hours:
            if hour.start>=TEST:raw_by_key[(series,hour.start)]=grouped[hour.start]
        all_hours.extend(hours)
        profile.update(complete_review_windows=len(hours),incomplete_hours_excluded=len({b.time.replace(minute=0,second=0,microsecond=0) for b in bars})-len(hours))
        profiles.append(profile)
    all_hours.sort(key=lambda h:(h.start,h.series))
    rolling=Rolling();rows=[];lineage=[];before=None;abstained={}
    for hour in all_hours:
        if hour.start>=TEST and before is None:before=rolling.snapshot()
        row,ref=rolling.step(hour)
        lineage.append(dict(ref,series=hour.series,start=hour.start.isoformat()))
        if row is not None:rows.append(row)
        else:abstained[block(hour.start)]=abstained.get(block(hour.start),0)+1
    feature_seconds=perf_counter()-feature_start
    partitions={name:[r for r in rows if block(r.window_start)==name] for name in ("fit","selection","calibration","heldback")}
    fingerprint=sha256(("shock-window-v1|"+"|".join(p["source_sha256"] for p in profiles)).encode()).hexdigest()
    common=dict(fit_rows=partitions["fit"],selection_rows=partitions["selection"],calibration_rows=partitions["calibration"],
        candidates=(),goal=GOAL,calibration_rate=RATE,feature_metadata=METADATA,source_fingerprint=fingerprint)
    packages=[]
    for candidate in CANDIDATES:
        started=perf_counter()
        fitted=build_lens_package(**dict(common,candidates=(candidate,)))
        path=out/f"candidate-{candidate.version}.json";fitted.save(path)
        packages.append((load_lens_package(path,CANDIDATES),perf_counter()-started))
    primary=next(p for p,_ in packages if p.candidate.version==PRIMARY)
    primary.save(out/"lens.json")
    held=partitions["heldback"]
    comparison,observations=_comparison(packages,held)
    actual=observations[PRIMARY]
    with (out/"heldback-hour-scores.csv").open("w",newline="") as file:
        writer=csv.writer(file);writer.writerow(["series","hour_start",*FEATURES,"score","flag","observation_id","minute_evidence_ids"])
        for row,obs in zip(held,actual,strict=True):
            writer.writerow([row.subject,row.window_start.isoformat(),*[row.feature_values[key] for key in FEATURES],
                             obs.value["score"],obs.value["is_anomaly"],obs.observation_id," ".join(row.supporting_event_ids)])
    save(out/"rolling-lineage.json",lineage)
    replay=_runtime_replay(out,[(h.series,raw_by_key[(h.series,h.start)]) for h in all_hours if h.start>=TEST],held,actual,before,package=primary)
    save(out/"runtime-replay.json",replay)
    report=build_lens_review_report(primary,actual)
    report["fit_diagnostics"].update({"source_profile":profiles,"abstentions_by_block":abstained,"source_scan_and_feature_seconds":feature_seconds,
                                      "comparisons":comparison,"runtime_replay":replay})
    report["ontology"]=ontology_result(profiles)
    report["ontology"]["derived_features"]=[{"label":m["label"],"recipe":m["source_recipe"],"unit":m["unit"]} for m in METADATA]
    report["ontology"]["mappings"][-1]={
        "source":"Completed source hour","meaning":"Within-hour realized price variability",
        "relationship":"60 minute closes; past 48 eligible hours supply adaptive reference; no cross-market join",
        "status":"Accepted"}
    report["bau"]=replay
    report["shock_comparison"]=comparison
    primary_comparison=next(c for c in comparison if c["candidate"]==PRIMARY)
    report["shock_chart"]=_chart(held,actual,primary_comparison["episodes"])
    report["limitations"].extend(["Staged for human review, not approved live. Fixed EWMA primary chosen for persistence purpose before scoring heldback; alternative workload comparisons are not accuracy.", "No market regime labels or predictive trading claim."])
    enrich(report)
    save(out/"review-report.json",report)
    summary={"primary":PRIMARY,"source_profiles":profiles,"partitions":{k:len(v) for k,v in partitions.items()},"abstained":abstained,
             "comparison":[{k:v for k,v in c.items() if k!="episodes"} for c in comparison],"chart":report["shock_chart"],
             "runtime":replay,"status":"staged review-only; not human-approved"}
    save(out/"summary.json",summary)
    text=render_lens_review_html(report,context=_display(report))
    (out/"review-dashboard.html").write_text(text.replace("</header>","</header>"+_extension(report),1))
    (out/"lens-semantics.md").write_text(
        f"# Staged persistence lens: {primary.version}\n\nSource fingerprint: {fingerprint}\n\n"
        f"Primary frozen threshold: {primary.threshold:.16g}. Pending human approval.\n\n"+
        Path(__file__).with_name("SHOCKS.md").read_text())
    print(summary["partitions"],summary["abstained"],summary["comparison"])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--eurusd",required=True,type=Path);parser.add_argument("--btc",required=True,type=Path);parser.add_argument("--out",required=True,type=Path)
    args=parser.parse_args();build_shocks(args.eurusd,args.btc,args.out)
