"""Rerender a frozen real GDELT receipt without fetching or rerunning intake."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

from reflex.core.models.events import NativeEvent
from lens import observation_id, policy_digest, score_payload, version
from report import make_report, render_saved_report


def render(receipt: Path, out: Path) -> dict:
    """Check archived source, policy and observations before presentation only."""
    receipt,out=receipt.resolve(),out.resolve()
    names=("source-profile.json","ontology-result.json","reaction-approval.json",
           "stream-replay.json","observations.json","review.json","released-aggregates.jsonl")
    payloads={name:(receipt/name).read_bytes() for name in names}
    profile,ontology,approval,replay,observed,original=(json.loads(payloads[name]) for name in names[:-1])
    if (approval["policy_sha256"]!=policy_digest() or approval["reaction"]["version"]!=version()
            or approval["human_approval"] or approval["external_actions"]):
        raise ValueError("saved rule identity or scope differs from the current presentation")
    if (original["source_fingerprint"]!=profile["source_archive_sha256"]
            or original["lens"]["policy_sha256"]!=approval["policy_sha256"]
            or original["replay"]["stream_evidence"]!=replay
            or any(original["ontology"].get(key)!=value for key,value in ontology.items())):
        raise ValueError("saved report source, ontology or replay differs from its original receipt")
    events=[]
    records=payloads[names[-1]].splitlines(keepends=True)
    n=len(observed)
    if (len(records)!=n+2 or n!=profile["publisher_count"]
            or replay["source_checkpoint"]["byte_offset"]!=sum(map(len,records[:n+1]))):
        raise ValueError("saved aggregate/file checkpoint differs from actual real, duplicate and schema-control rows")
    for raw in records[:n]:
        events.append(NativeEvent.model_validate_json(raw))
    if (len({event.event_id for event in events})!=n
            or any(event.provenance["source_archive_sha256"]!=profile["source_archive_sha256"] for event in events)
            or any(obs["event_id"]!=observation_id(event) or obs["payload"]!=score_payload(event)
                   for event,obs in zip(events,observed,strict=True))
            or records[n]!=records[0] or json.loads(records[n+1])["event_id"]!="synthetic-schema-change-control"):
        raise ValueError("saved real aggregate or control receipt differs from its scored evidence")
    if sum(event.attributes["record_count"] for event in events)!=profile["row_count"]:
        raise ValueError("saved aggregate denominator differs from source profile")
    report,html=make_report(events,observed,profile,replay,ontology)
    proof_fields=("observation_count","alert_count","all_publisher_observations","abstentions")
    if any(report["replay"][key]!=original["replay"][key] for key in proof_fields):
        raise ValueError("saved report counts differ from its actual observations")
    out.mkdir(parents=True)
    report["presentation_receipt"]={"mode":"rerender saved receipt; no new intake or external fetch",
        "source_files_sha256":{name:sha256(content).hexdigest() for name,content in payloads.items()}}
    (out/"review.json").write_text(json.dumps(report,indent=2,ensure_ascii=False,sort_keys=True)+"\n")
    (out/"review.html").write_text(html,encoding="utf-8")
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    source=parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--receipt",type=Path)
    source.add_argument("--saved-report",type=Path,help="Rerender already verified report, without accessing raw receipts.")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    if args.saved_report:
        report=json.loads(args.saved_report.read_text())
        args.output.mkdir(parents=True,exist_ok=True)
        (args.output/"review.html").write_text(render_saved_report(report),encoding="utf-8")
    else:
        report=render(args.receipt,args.output)
    print(json.dumps({"review":str(args.output/"review.html"),"replay":report["replay"]["observation_count"],
        "mode":"saved display evidence only" if args.saved_report else report["presentation_receipt"]["mode"]},indent=2))
