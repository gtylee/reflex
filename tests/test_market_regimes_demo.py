"""Market review example source mapping, causal features and real Reaction."""

from datetime import timedelta
import importlib.util
from math import exp
from pathlib import Path

import numpy as np
import pytest
from reflex.core import build_lens_package, load_lens_package
from reflex.core.models.features import EventWindowFeatures


@pytest.fixture
def modules(monkeypatch):
    example = Path(__file__).resolve().parents[1]/"examples/reflex-builder/market-regimes"
    monkeypatch.syspath_prepend(str(example))
    import market_source as source
    import market_lens as lens
    spec = importlib.util.spec_from_file_location("market_regime_build", example/"build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    return source, lens, build


def test_eur_close_only_and_gaps(modules, tmp_path):
    source, _, _ = modules
    path = tmp_path/"eur.csv"
    lines = [source.EUR_HEADER.decode()]
    # Actual positional OHLC: O,H,L,C but deliberately inconsistent header.
    # Two complete hours, duplicate timestamp invalidates the second one.
    for i in range(120):
        at = source.START + i*source.MINUTE
        row = f"{at:%d/%m/%Y;%H:%M:%S};1;2;0.9;1.1;7"
        lines.append(row)
        if i == 60:
            lines.append(row)
    path.write_text("\n".join(lines)+"\n")
    bars, profile = source.read_bars(path, source.EUR)
    windows, coverage = source.complete_hours(bars, source.EUR)
    assert profile["source_data_rows"] == 121
    assert profile["duplicate_timestamp_rows"] == 1
    assert profile["declared_ohlc_order_violation_rows"] == 120
    assert profile["alternative_positional_ohlc_consistent_rows"] == 120
    assert len(bars) == 119
    assert bars[0].close == 1.1
    assert coverage["complete_review_windows"] == 1
    assert coverage["incomplete_hours_excluded"] == 1
    assert len(set(windows[0].supporting_event_ids)) == 60
    assert all(value == 0 for value in windows[0].feature_values.values())


def test_btc_epoch_and_descending_order(modules, tmp_path):
    source, _, _ = modules
    path = tmp_path/"btc.csv"
    lines = ["https://www.CryptoDataDownload.com",source.BTC_HEADER.decode()]
    for i in (2,1,0):
        at = source.START + i*source.MINUTE
        # One timestamp-label disagreement is excluded rather than filled.
        epoch = int(at.timestamp()*1000)+(60000 if i==1 else 0)
        lines.append(f"{epoch},{at:%Y-%m-%d %H:%M:%S},BTC/USDT,9,11,8,10,0,0,0")
    path.write_text("\n".join(lines)+"\n")
    bars, profile = source.read_bars(path, source.BTC)
    assert [bar.time for bar in bars] == [source.START,source.START+2*source.MINUTE]
    assert profile["invalid_selected_rows"] == 1
    assert profile["gaps_over_one_minute"] == 1
    assert source.complete_hours(bars,source.BTC)[0] == []


def test_causal_path_features_against_segment_integrals(modules):
    source, _, _ = modules
    x = np.array([0., *[float(i*i%13) for i in range(1,30)]])
    bars = [source.MinuteBar(source.START+i*source.MINUTE, exp(v/10000),str(i))
            for i,v in enumerate(x)]
    rv, move, area = source.half_features(bars,signature=True)
    stx = sxt = 0.
    for j in range(29):
        dt = 1/29
        dx = x[j+1]-x[j]
        stx += (j/29)*dx+0.5*dt*dx
        sxt += x[j]*dt+0.5*dt*dx
    assert rv == pytest.approx(np.linalg.norm(np.diff(x)),abs=1e-10)
    assert move == pytest.approx(x[-1],abs=1e-10)
    assert area == pytest.approx((stx-sxt)/2,abs=1e-10)
    linear = [source.MinuteBar(source.START+i*source.MINUTE,exp(i/10000),str(i)) for i in range(30)]
    assert source.half_features(linear,signature=True)[2] == pytest.approx(0,abs=1e-10)
    later = [source.MinuteBar(source.START+(30+i)*source.MINUTE,exp(i/10000),str(i+30)) for i in range(30)]
    first,_ = source.complete_hours(bars+later,source.EUR)
    changed = [source.MinuteBar(b.time,exp(5*i/10000),b.evidence) for i,b in enumerate(later)]
    second,_ = source.complete_hours(bars+changed,source.EUR)
    assert first[0].feature_values[source.FEATURES[0]] != second[0].feature_values[source.FEATURES[0]]
    assert all(first[0].feature_values[f]==second[0].feature_values[f] for f in source.FEATURES[1:])
    # Source intervals are truly disjoint across hours and stage boundaries.
    next_hour = [source.MinuteBar(b.time+source.HOUR,b.close,"next-"+b.evidence) for b in bars+later]
    windows,_ = source.complete_hours(bars+later+next_hour,source.EUR)
    assert len(windows)==2
    assert set(windows[0].supporting_event_ids).isdisjoint(windows[1].supporting_event_ids)
    assert source.block(source.SELECT-source.HOUR)=="fit"
    assert source.block(source.SELECT)=="selection"
    assert source.block(source.CALIBRATE)=="calibration"
    assert source.block(source.TEST)=="heldback"


def _rows(source, start, count):
    rows = []
    for i in range(start,start+count):
        at = source.START+timedelta(hours=i)
        for series, factor in ((source.EUR,1),(source.BTC,5)):
            context = factor*(2+i%7)
            target = context*(0.7+0.1*(i%9)) + factor*int(i%17==0)
            vals = (target, context, factor*((i%5)-2),factor*((i%13)-6))
            rows.append(EventWindowFeatures(subject=series,window_start=at,
                window_end=at+source.HOUR,feature_values=dict(zip(source.FEATURES,vals,strict=True)),
                supporting_event_ids=tuple(f"{series}-{i}-{j}" for j in range(60)),
                event_count=60,cohort=series))
    return rows


def test_frozen_candidate_calibration_and_replay(modules,tmp_path):
    source,lens,build = modules
    fit,selection,cal,test = (_rows(source,start,count) for start,count in ((0,35),(35,10),(45,30),(75,6)))
    package=build_lens_package(fit_rows=fit,selection_rows=selection,calibration_rows=cal,
        candidates=lens.CANDIDATES,goal=build.GOAL,calibration_rate=.1,
        feature_metadata=source.FEATURE_METADATA,source_fingerprint="synthetic-test")
    package.save(tmp_path/"lens.json")
    loaded=load_lens_package(tmp_path/"lens.json",lens.CANDIDATES)
    assert package.version==loaded.version
    assert loaded.manifest["refit_row_count"] == len(fit)+len(selection)
    cal_scores=loaded.candidate.score(loaded.model,cal)
    assert loaded.threshold == np.quantile(cal_scores,.9,method="higher")
    assert loaded.manifest["calibration_alert_count"] == sum(s>loaded.threshold for s in cal_scores)
    observations=loaded.score(test)
    assert [o.value["is_anomaly"] for o in observations] == [o.value["score"]>loaded.threshold for o in observations]
    result=build.replay(tmp_path,test,observations)
    assert result["observations"] == len(test)
    assert result["duplicate_releases"] == 2
    assert result["batch_reaction_agreement"]
    assert result["runtime_llm_calls"] == 0
    assert [b["reopened_previous_checkpoint"] for b in result["batches"]] == [False,True,True]
    assert all(b["successful_receipts"] == b["review_flags"]+b["record_only"] for b in result["batches"])
    bau=build.bau_result(result)
    assert bau["batch_match"] and not bau["external_actions"]
    assert bau["batches"][-1]["cursor"]==len(test)
    assert bau["batches"][-1]["decision_cursor"]==len(test)
    unsupported=test[0].model_copy(update={"subject":"unseen"})
    with pytest.raises(ValueError,match="unknown market"):
        loaded.candidate.score(loaded.model,[unsupported])
    negative=test[0].model_copy(update={"feature_values":dict(test[0].feature_values,observed_rv_bps=-1.)})
    with pytest.raises(ValueError,match="nonnegative"):
        loaded.candidate.score(loaded.model,[negative])


def test_visible_technical_walkthrough_uses_actual_saved_score(modules):
    source,lens,build = modules
    from reflex.review import build_lens_review_report
    from reflex.review_html import render_lens_review_html
    from market_review_context import review_context

    fit,selection,cal,test = (_rows(source,start,count) for start,count in ((0,35),(35,10),(45,30),(75,6)))
    package=build_lens_package(fit_rows=fit,selection_rows=selection,calibration_rows=cal,
        candidates=lens.CANDIDATES,goal=build.GOAL,calibration_rate=.02,
        feature_metadata=source.FEATURE_METADATA,source_fingerprint="synthetic-test")
    test[0]=test[0].model_copy(update={"feature_values":dict(test[0].feature_values,observed_rv_bps=10000.)})
    report=build_lens_review_report(package,package.score(test))
    item=report["flagged_examples_by_driver"][0]
    context=review_context(report)
    assert f"{item['score']:.5f}" in context.technical.score_explanation
    assert f"{item['threshold']:.5f}" in context.technical.score_explanation
    assert f"{item['reference_details']['log_residual_scale']:.6f}" in context.technical.score_explanation
    assert "Worked example" in context.technical.score_explanation
    html=render_lens_review_html(report,context=context)
    assert "How REFLEX actually works" in html
    assert f"{item['score']:.5f}" in html
    assert "No reviewer verdicts have been recorded" in html
