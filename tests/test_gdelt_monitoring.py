"""GKG aggregate demo checks using explicitly synthetic codebook-shaped rows."""
from __future__ import annotations

import json
from pathlib import Path
import os
import subprocess
import sys
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT/"examples/reflex-builder/gdelt-monitoring/run.py"


def _row(i, publisher, tags, *, timestamp="20261203210000", collection="1"):
    fields=[f"record-{i}",timestamp,collection,publisher,f"https://example.invalid/{i}",
            "", "", tags] + [""]*19
    return "\t".join(fields)


def _source(path, rows):
    with ZipFile(path,"w") as z:
        z.writestr("batch.gkg.csv","\n".join(rows)+"\n")
    return path


def _run(source, output):
    env={**os.environ,"PYTHONPATH":str(ROOT/"src")}
    return subprocess.run([sys.executable,str(DEMO),"--archive",str(source),
                           "--output",str(output)],capture_output=True,text=True,
                          cwd=ROOT,env=env,timeout=30)


def test_rule_majority_ties_low_support_and_actual_listener_replay(tmp_path):
    rows=[]
    for publisher,n,marked in (("business",12,8),("tie",10,5),("sparse",3,3),("other",20,2)):
        for j in range(n):
            # Duplicate prefix tags count once per GKG record. Unknown tags
            # are never emitted or used to infer factual economic outcomes.
            tags="ECON_INFLATION;ECON_INFLATION" if j<marked else ""
            rows.append(_row(len(rows),publisher,tags))
    source=_source(tmp_path/"synthetic.zip",rows)
    out=tmp_path/"output"
    result=_run(source,out)
    assert result.returncode==0,result.stderr
    profile=json.loads((out/"source-profile.json").read_text())
    assert profile["row_count"]==45 and profile["economic_record_count"]==18
    assert profile["publisher_count"]==4 and profile["missing_legacy_themes"]==27
    audit=json.loads((out/"review.json").read_text())
    assert audit["lens"]["fitted_package"] is False
    assert audit["calibration"]["status"]=="not calibrated"
    assert audit["replay"]["observation_count"]==3
    assert audit["replay"]["alert_count"]==1 and audit["replay"]["abstentions"]==1
    obs={o["payload"]["publisher"]:o["payload"] for o in json.loads((out/"observations.json").read_text())}
    assert obs["business"]["review"] is True
    assert obs["tie"]["review"] is False and not obs["tie"]["abstained"]
    assert obs["sparse"]["abstained"] and not obs["sparse"]["review"]
    replay=json.loads((out/"stream-replay.json").read_text())
    assert replay["baseline_exact_payload_match"]
    assert replay["topic_decisions"]==4 and replay["source_checkpoint"]["duplicate_count"]==1
    assert replay["synthetic_schema_control"]["status"]=="pending_schema_review"
    assert replay["synthetic_schema_control"]["cursor_line"]==5
    assert replay["runtime_llm_calls"]==0 and replay["external_actions"] is False
    html=(out/"review.html").read_text()
    assert "There is no historical baseline" in html and "Fixed illustrative majority rule" in html
    assert "What the source means (ontology)" in html and "Zero approved joins" in html
    assert "Synthetic schema-control row" in html and "How the local intake ran" in html
    assert "Held-back arrival demonstration, not a live feed" in html
    assert "https://example.invalid" not in html
    assert "https://example.invalid" not in (out/"released-aggregates.jsonl").read_text()


@pytest.mark.parametrize("rows",[
    [_row(1,"one",""),_row(1,"one","")],
    [_row(1,"one",""),_row(2,"one","",timestamp="20261203211500")],
    [_row(1,"one","",collection="2")],
])
def test_malformed_or_mixed_release_fails_before_report(tmp_path,rows):
    source=_source(tmp_path/"synthetic.zip",rows)
    out=tmp_path/"output"
    result=_run(source,out)
    assert result.returncode!=0
    assert not (out/"review.html").exists()


def test_prior_ontology_summary_cannot_be_reused_on_another_archive(tmp_path):
    source=_source(tmp_path/"synthetic.zip",[_row(1,"one","")])
    summary=tmp_path/"prior.json"
    summary.write_text(json.dumps({"sample":{
        "preserved_raw_archives":{"gkg":{"sha256":"0"*64}},
        "batch_timestamp_utc":"20261203210000","full_batch_rows":{"gkg":1}},
        "luna_interpretation":{"status":"awaiting_semantic_review","relationships":[]},
        "profile":{"accepted_relationship_hypotheses":[]}}))
    output=tmp_path/"out"
    result=subprocess.run([sys.executable,str(DEMO),"--archive",str(source),
                           "--discovery-summary",str(summary),"--output",str(output)],
                          capture_output=True,text=True,cwd=ROOT,
                          env={**os.environ,"PYTHONPATH":str(ROOT/"src")},timeout=30)
    assert result.returncode!=0
    assert "prior ontology evidence differs" in result.stderr
    assert not (output/"review.html").exists()
