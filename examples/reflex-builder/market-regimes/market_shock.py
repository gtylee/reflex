"""Causal realized-variability windows, fixed shock scores, and incident policy."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import expm1, isfinite, log1p
from statistics import median
from typing import Any

import numpy as np
from reflex.core.models.events import stable_id
from reflex.core.models.features import EventWindowFeatures

from market_source import HOUR, MINUTE

FEATURES=("observed_hour_rv_bps","prior_median_rv_bps","robust_excess","ewma_excess","cusum_excess")
OBSERVED,REFERENCE,Z,EWMA,CUSUM=FEATURES
METADATA=(
    {"name":OBSERVED,"label":"Realized hourly variability","unit":"bp","description":"59 within-hour close-to-close log returns, root sum squares, in basis points; not annualized.","source_recipe":"1e4 * sqrt(sum(diff(log(60 minute closes))**2))"},
    {"name":REFERENCE,"label":"Recent typical hourly variability","unit":"bp","description":"Median log1p(RV) of the preceding 48 eligible market hours, converted back to bp; current hour excluded.","source_recipe":"expm1(median(log1p(previous 48 eligible hour RVs)))"},
    {"name":Z,"label":"Instantaneous high-variability excess","unit":"robust scale","description":"One-sided positive deviation above prior rolling log-RV median, normalized by prior rolling MAD.","source_recipe":"max(0, (log1p(current RV)-median(previous log1p RV))/(1.4826*MAD(previous log1p RV)))"},
    {"name":EWMA,"label":"Smoothed high-variability excess","unit":"robust scale","description":"Contiguous-hour exponential mean of positive z; reset across missing hours.","source_recipe":"0.35*max(0,z)+0.65*previous EWMA"},
    {"name":CUSUM,"label":"Accumulated high-variability excess","unit":"robust scale","description":"Contiguous-hour one-sided CUSUM of signed z above an allowance 0.5; reset across missing hours.","source_recipe":"max(0, previous CUSUM + signed z - 0.5)"},
)
HISTORY=48
MAX_HISTORY=timedelta(days=7)
RATE=.02
LENS_ID="market.realized-variability-shock"
EVENT_TYPE="market.realized-hour-completed"


@dataclass(frozen=True)
class Hour:
    series: str
    start: datetime
    rv: float
    evidence: tuple[str,...]

    @property
    def identity(self):
        return stable_id(EVENT_TYPE,self.series,self.start.isoformat(),*self.evidence)


def hours_from_bars(bars,series):
    """Deterministic full-hour aggregation; no imputed hours or cross-gap returns."""
    groups={}
    for bar in bars:
        at=bar.time.replace(minute=0,second=0,microsecond=0)
        groups.setdefault(at,[]).append(bar)
    result=[]
    for at,group in sorted(groups.items()):
        if len(group)!=60 or any(bar.time!=at+i*MINUTE for i,bar in enumerate(group)):
            continue
        prices=np.array([bar.close for bar in group])
        rv=float(1e4*np.linalg.norm(np.diff(np.log(prices))))
        result.append(Hour(series,at,rv,tuple(bar.evidence for bar in group)))
    return result


class Rolling:
    """Incremental deterministic state. References contain only already-released hours."""
    def __init__(self, snapshot=None):
        self.groups={}
        for series, group in (snapshot or {}).items():
            self.groups[series]={"history":deque((datetime.fromisoformat(t),rv,identity) for t,rv,identity in group["history"]),
                                 "ewma":group["ewma"],"cusum":group["cusum"],
                                 "last":datetime.fromisoformat(group["last"]) if group["last"] else None}

    def snapshot(self):
        return {series:{"history":[[t.isoformat(),rv,identity] for t,rv,identity in group["history"]],
                        "ewma":group["ewma"],"cusum":group["cusum"],
                        "last":group["last"].isoformat() if group["last"] else None}
                for series,group in self.groups.items()}

    def step(self,hour):
        if (not isfinite(hour.rv) or hour.rv<0 or len(hour.evidence)!=60
                or len(set(hour.evidence))!=60 or hour.start.minute or hour.start.second or hour.start.microsecond):
            raise ValueError("unsupported full-hour source event")
        group=self.groups.setdefault(hour.series,{"history":deque(),"ewma":0.,"cusum":0.,"last":None})
        prior=group["last"]
        if prior is not None and hour.start<=prior:
            raise ValueError("hour duplicate or out of order; cursor must suppress duplicate")
        if prior is None or hour.start-prior!=HOUR:
            group["ewma"]=group["cusum"]=0.
        history=group["history"]
        while history and hour.start-history[0][0]>MAX_HISTORY:
            history.popleft()
        row=None
        lineage={"hour_id":hour.identity,"past_hour_ids":[item[2] for item in history],"status":"wash-in"}
        if len(history)==HISTORY:
            values=np.array([log1p(item[1]) for item in history])
            center=float(np.median(values)); spread=float(1.4826*np.median(abs(values-center)))
            lineage.update(log_center=center,log_scale=spread)
            if spread>1e-12:
                signed=(log1p(hour.rv)-center)/spread
                positive=max(0.,signed)
                group["ewma"]=.35*positive+.65*group["ewma"]
                group["cusum"]=max(0.,group["cusum"]+signed-.5)
                row=EventWindowFeatures(subject=hour.series,cohort=hour.series,window_start=hour.start,
                    window_end=hour.start+HOUR,feature_values=dict(zip(FEATURES,
                        (hour.rv,expm1(center),positive,group["ewma"],group["cusum"]),strict=True)),
                    supporting_event_ids=hour.evidence,event_count=60)
                lineage.update(status="assessed",signed_z=signed)
            else:
                lineage["status"]="zero prior spread; abstain"
                group["ewma"]=group["cusum"]=0.
        else:
            group["ewma"]=group["cusum"]=0.
        history.append((hour.start,hour.rv,hour.identity))
        if len(history)>HISTORY:history.popleft()
        group["last"]=hour.start
        return row,lineage


class ShockCandidate:
    """Prespecified causal statistic; calibration chooses workload cutoff, not truth."""
    lens_id=LENS_ID
    metric_name="selection_absolute_review_rate_drift_from_training_cutoff"
    feature_names=FEATURES
    provider="examples.reflex-builder.market-regimes.shocks"
    provider_version="1"

    def __init__(self,version,field):
        self.version,self.field=version,field

    def fit(self,rows):
        scores=[row.feature_values[self.field] for row in rows]
        return {"groups":sorted({row.subject for row in rows}),"training_cutoff":float(np.quantile(scores,1-RATE,method="higher")),
                "field":self.field,"training_rows":len(rows)}

    def score(self,model,rows):
        values=[]
        for row in rows:
            if row.subject not in model["groups"] or row.feature_values[self.field]<0:
                raise ValueError("unknown series or invalid shock statistic")
            values.append(row.feature_values[self.field])
        return values

    def validation_loss(self,model,rows):
        rate=sum(s>model["training_cutoff"] for s in self.score(model,rows))/len(rows)
        return abs(rate-RATE)

    def explain(self,model,row):
        score=self.score(model,[row])[0]
        return {"reason":"Review a high realized-variability statistic relative to recent history.",
                "features":dict(row.feature_values),
                "feature_references":{OBSERVED:row.feature_values[REFERENCE],self.field:0.},
                "reference_label":"Past 48 eligible market-hour realized variability and zero excess",
                "reference_details":{"reference_hours":HISTORY,"statistics":self.version,
                    "gap_policy":"reset persistence across absent hours"},
                "feature_residuals":{OBSERVED:row.feature_values[OBSERVED]-row.feature_values[REFERENCE]},
                "feature_contributions":{name:score if name==self.field else 0. for name in FEATURES},
                "contribution_semantics":"Exact candidate statistic is its score; prior price variability provides reference, not causal attribution."}

    def encode(self,model):return model
    def decode(self,payload):return dict(payload)
    def fit_diagnostics(self,model):
        return {"formula":self.field,"model":"fixed statistic; rolling reference has only previous eligible hours",
                "initial_training_cutoff":model["training_cutoff"]}


CANDIDATES=(ShockCandidate("rolling-mad-v1",Z),ShockCandidate("ewma-v1",EWMA),ShockCandidate("cusum-v1",CUSUM))


def incidents(rows,observations):
    """Causal onset on first flag, sustained after two flags, recovery after two consecutive unflags."""
    result=[]; active={};last={}
    for row,obs in zip(rows,observations,strict=True):
        series=row.subject; at=row.window_start
        episode=active.get(series)
        if episode and (at-last[series]!=HOUR):
            episode.update(end=last[series].isoformat(),end_reason="gap; recovery unobserved")
            result.append(episode);active.pop(series);episode=None
        flagged=bool(obs.value["is_anomaly"])
        if flagged and episode is None:
            episode={"series":series,"onset":at.isoformat(),"flags":0,"hours":0,"quiet":0,
                     "observations":[],"peak_rv_bps":0.,"peak_ratio":0.,"sustained":False}
            active[series]=episode
        if episode:
            episode["hours"]+=1
            episode["observations"].append(obs.observation_id)
            rv=row.feature_values[OBSERVED]; ref=row.feature_values[REFERENCE]
            episode["peak_rv_bps"]=max(episode["peak_rv_bps"],rv)
            episode["peak_ratio"]=max(episode["peak_ratio"],rv/ref if ref>0 else 0.)
            if flagged:
                episode["flags"]+=1;episode["quiet"]=0
                episode["sustained"]=episode["flags"]>=2
                episode["last_flag"]=at.isoformat()
            else:
                episode["quiet"]+=1
                if episode["quiet"]==2:
                    episode.update(end=at.isoformat(),end_reason="two consecutive assessed nonflags")
                    result.append(episode);active.pop(series)
        last[series]=at
    for series,episode in active.items():
        episode.update(end=last[series].isoformat(),end_reason="right-censored at study end")
        result.append(episode)
    return sorted(result,key=lambda e:(e["onset"],e["series"]))
