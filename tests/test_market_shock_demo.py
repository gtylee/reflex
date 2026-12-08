"""Check past-only state, gap handling and original raw-hour replay."""

from datetime import timedelta
from math import exp
from pathlib import Path
from types import SimpleNamespace

import pytest
from reflex.core import build_lens_package
from reflex.core.models.features import EventWindowFeatures


@pytest.fixture
def modules(monkeypatch):
    path=Path(__file__).resolve().parents[1]/"examples/reflex-builder/market-regimes"
    monkeypatch.syspath_prepend(str(path))
    import market_shock as shock
    import market_source as source
    import shock_demo as demo
    return source,shock,demo


def _hour(source,shock,series,i,rv):
    at=source.START+i*source.HOUR
    return shock.Hour(series,at,rv,tuple(f"{series}-{i}-{j}" for j in range(60)))


def test_rolling_reference_strict_past_and_restart(modules):
    source,shock,_=modules
    rolling=shock.Rolling()
    for i in range(48):
        row,lineage=rolling.step(_hour(source,shock,source.BTC,i,3+i%7))
        assert row is None
    snapshot=rolling.snapshot()
    event=_hour(source,shock,source.BTC,48,1000.)
    row,lineage=rolling.step(event)
    assert lineage["hour_id"] not in lineage["past_hour_ids"]
    assert len(lineage["past_hour_ids"])==48
    row_low,lineage_low=shock.Rolling(snapshot).step(_hour(source,shock,source.BTC,48,4.))
    assert row.feature_values[shock.REFERENCE]==row_low.feature_values[shock.REFERENCE]
    assert lineage["log_scale"]==lineage_low["log_scale"]
    assert row.feature_values[shock.Z]>row_low.feature_values[shock.Z]
    assert row.feature_values[shock.EWMA]==pytest.approx(.35*row.feature_values[shock.Z])
    assert shock.Rolling(snapshot).step(event)==(row,lineage)
    later,lineage=rolling.step(_hour(source,shock,source.BTC,50,1000.))
    assert later.feature_values[shock.EWMA]==pytest.approx(.35*later.feature_values[shock.Z])
    assert later.feature_values[shock.CUSUM]==pytest.approx(max(0,lineage["signed_z"]-.5))
    with pytest.raises(ValueError,match="duplicate or out of order"):
        rolling.step(_hour(source,shock,source.BTC,50,1000.))


def test_zero_prior_spread_abstains(modules):
    source,shock,_=modules
    rolling=shock.Rolling()
    for i in range(48):rolling.step(_hour(source,shock,source.BTC,i,5.))
    row,lineage=rolling.step(_hour(source,shock,source.BTC,48,80.))
    assert row is None
    assert lineage["status"]=="zero prior spread; abstain"


def test_incident_onset_recovery_and_gap_censoring(modules):
    source,shock,_=modules
    def row(i):
        at=source.START+i*source.HOUR
        return EventWindowFeatures(subject=source.BTC,cohort=source.BTC,window_start=at,window_end=at+source.HOUR,
             feature_values=dict(zip(shock.FEATURES,(30.,10.,3.,2.,1.),strict=True)),
             supporting_event_ids=(str(i),),event_count=1)
    def obs(i,flag):
        return SimpleNamespace(observation_id=str(i),value={"is_anomaly":flag})
    indices=[0,1,2,3,5,7,8]
    flags=[True,True,False,False,True,False,True]
    episodes=shock.incidents([row(i) for i in indices],[obs(i,f) for i,f in zip(indices,flags,strict=True)])
    first,second,third=episodes
    assert first["flags"]==2 and first["sustained"] and first["hours"]==4
    assert first["end_reason"]=="two consecutive assessed nonflags"
    assert second["end_reason"]=="gap; recovery unobserved"
    assert third["end_reason"]=="right-censored at study end"


def test_released_raw_hours_match_causal_offline_reaction(modules,tmp_path):
    source,shock,demo=modules
    rolling=shock.Rolling();rows=[];raw=[];checkpoint=None
    for i in range(138):
        for market,factor in ((source.BTC,2),(source.EUR,1)):
            if i==130 and checkpoint is None:checkpoint=rolling.snapshot()
            at=source.START+i*source.HOUR
            amplitude=(1+i%9)*factor
            if i==134:amplitude*=20
            bars=[source.MinuteBar(at+j*source.MINUTE,exp(amplitude*((j%4)-1.5)/10000),
                   f"{market}:{i}:{j}") for j in range(60)]
            hours=shock.hours_from_bars(bars,market);assert len(hours)==1
            row,_=rolling.step(hours[0])
            if row is not None:rows.append(row)
            if i>=130:raw.append((market,bars))
    fit,selection,cal,held=rows[:90],rows[90:120],rows[120:164],rows[164:]
    package=build_lens_package(fit_rows=fit,selection_rows=selection,calibration_rows=cal,
        candidates=(shock.CANDIDATES[1],),goal=demo.GOAL,calibration_rate=.02,
        feature_metadata=shock.METADATA,source_fingerprint="synthetic-shock-replay")
    package.save(tmp_path/"lens.json")
    expected=package.score(held)
    result=demo._runtime_replay(tmp_path,raw,held,expected,checkpoint,package=package)
    assert result["batch_match"] and result["runtime_model_calls"]==0
    assert result["batches"][-1]["completed_cases"]==len(held)==16
    assert len(result["batches"])==3
    assert result["batches"][-1]["decision_cursor"]==len(held)


def test_final_report_temporal_scope_and_two_distinct_questions(modules):
    source,shock,demo=modules
    import combined_report
    # Exact small recorded diagnostic payload (not a claim about real market outcomes).
    comparison=[
        {"candidate":version,"selection_rate_drift":.01,"threshold":2.,"calibration_flags":2,
         "calibration_rows":100,"heldback_rows":575,"heldback_flags":0,"incidents":0,"sustained_incidents":0,
         "recovered_incidents":0,"censored_incidents":0,"build_ms":1.,"package_score_us_per_hour":2.,"episodes":[]}
        for version in (c.version for c in shock.CANDIDATES)]
    report={"shock_comparison":comparison,"shock_chart":None,"bau":{}}
    demo.enrich(report)
    assert "current hour excluded" in str(report["temporal_contract"])
    assert report["incident_summary"]["metrics"][0]["value"]==0
    assert report["workload_summary"]["eligible"]==575
    assert report["workload_summary"]["point_flags"]==0
    context=demo._display(report)
    assert context.review_intent=="regime_review"
    assert context.quick_summary.word_count+len(context.title.split())<=100
    assert context.features[shock.EWMA].comparison_feature==shock.OBSERVED
    assert context.features[shock.EWMA].comparison_kind=="score_only"
    assert context.features[shock.OBSERVED].display_unit=="bp"
    assert "No independent labels" in demo._extension(report)
    revision={"context_flags":15,"signature_flags":14,"signature_only":0}
    candidate_metrics=[{"candidate":name,"selection_unpenalized_log_mae":.1,"selection_penalized_log_mae":.1,
                        "heldback_balanced_log_mae":.2,"heldback_flags":n,"raw_score_latency":{"median_ms":.001}}
                       for name,n in (("median-v1",5),("context-v1",15),("signature-v1",14))]
    section=combined_report._forecast_section({"fit_diagnostics":{"staging_revision":revision,
                  "candidate_comparison_and_cost":candidate_metrics},"replay":{"observation_count":575}})
    assert "0 additional flags" in section
    assert "untouched later period" in section
    assert "not a detector of sustained economic regimes" in section
    assert '<details><summary>Separate experiment: completed forecast errors</summary>' in section


def test_episode_chart_precedes_collapsed_methods_and_uses_domain_values(modules):
    _,shock,demo=modules
    episode={"series":"BTC/USDT (UTC)","onset":"2021-01-29T09:00:00+00:00",
        "end":"2021-01-29T12:00:00+00:00","end_reason":"two consecutive assessed nonflags",
        "flags":2,"peak_rv_bps":620.565,"peak_ratio":5.1709}
    report={"shock_comparison":[
        {"candidate":candidate.version,"heldback_flags":2,"incidents":1,
         "sustained_incidents":1,"threshold":2.5,"calibration_flags":2,"calibration_rows":100,
         "package_score_us_per_hour":10.,"episodes":[episode]} for candidate in shock.CANDIDATES],
        "shock_chart":{"incident":episode,"points":[
            {"start":episode["onset"],"observed":620.565,"typical":120.01,"score":2.8367,"flag":True},
            {"start":"2021-01-29T10:00:00+00:00","observed":297.835,"typical":124.35,"score":2.7,"flag":True}]}}
    context=demo._display(report)
    assert "1 sustained review episode; 2 flagged hours" in context.quick_summary.finding
    assert "620.6 bp" in context.quick_summary.example and "5.2×" in context.quick_summary.example
    assert "2.8367" not in context.quick_summary.finding
    chart_html=context.charts[0].render()
    html=chart_html+demo._extension(report)
    assert html.index("<svg")<html.index("Compare the three monitoring methods")
    assert "Two assessed hours without flags" in html and "UTC" in html
    assert "620.565" in html and "120.01" in html
    assert '<details><summary>Exact plotted values' in html
    assert '<details><summary>Compare the three monitoring methods</summary>' in html


def test_market_helpers_coexist_with_a_preloaded_other_example():
    """Import the real BPI builder first, then market modules in the same process."""
    import os
    import subprocess
    import sys

    root=Path(__file__).resolve().parents[1]
    examples=root/"examples/reflex-builder"
    env=dict(os.environ,PYTHONPATH=os.pathsep.join((str(root/"src"),str(examples/"bpi2017"))))
    program=(
        "import sys, build as bpi_build\n"
        f"sys.path.insert(0, {str(examples/'market-regimes')!r})\n"
        "import shock_demo, reframe_forecast, market_regime_build\n"
        "assert sys.modules['build'] is bpi_build\n"
        "assert shock_demo.save is market_regime_build.save\n"
        "assert reframe_forecast.replay is market_regime_build.replay\n"
    )
    subprocess.run([sys.executable,"-c",program],cwd=root,env=env,check=True)
