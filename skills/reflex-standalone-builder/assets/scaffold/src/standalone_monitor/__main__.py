import argparse
import html
import json
from pathlib import Path

from .demo import generate, analyze, TemperatureLens
from .runtime import Monitor
from . import shipping

parser = argparse.ArgumentParser(description="Standalone local review-only monitor")
parser.add_argument("--example", choices=["temperature", "shipping"], default="temperature")
sub = parser.add_subparsers(dest="command", required=True)
gen = sub.add_parser("generate-demo")
gen.add_argument("directory", type=Path)
fit = sub.add_parser("analysis")
for name in ("training", "holdout", "artifact"):
    fit.add_argument(name, type=Path)
for command in ("replay", "bau", "report", "feedback"):
    p = sub.add_parser(command)
    for name in ("db", "source", "artifact", "approval"):
        p.add_argument(name, type=Path)
    if command in ("replay", "bau"):
        p.add_argument("--batch", type=int, default=100)
    if command == "report":
        p.add_argument("output", type=Path)
    if command == "feedback":
        p.add_argument("offset", type=int)
        p.add_argument("disposition", choices=["confirmed", "dismissed", "uncertain"])
        p.add_argument("--reason", default="")
        p.add_argument("--reviewer-context", default="")
args = parser.parse_args()
if args.command == "generate-demo":
    (shipping.generate if args.example == "shipping" else generate)(args.directory)
elif args.command == "analysis":
    print(json.dumps((shipping.analyze if args.example == "shipping" else analyze)(args.training, args.holdout, args.artifact), indent=2))
else:
    lens = shipping.ShippingLens(json.loads(args.artifact.read_bytes())["lens"]) if args.example == "shipping" else TemperatureLens()
    monitor = Monitor(args.db, args.source, args.artifact, args.approval, lens)
    try:
        if args.command in ("replay", "bau"):
            print(monitor.consume(args.batch))
        elif args.command == "feedback":
            monitor.review(args.offset, args.disposition, reason=args.reason, reviewer_context=args.reviewer_context)
        else:
            counts = dict(monitor.db.execute("SELECT kind,count(*) FROM receipts GROUP BY kind").fetchall())
            cursor = dict(monitor.cursor())
            rows = monitor.db.execute("SELECT * FROM receipts ORDER BY offset")
            with args.output.open("w") as stream:
                stream.write("<!doctype html><meta charset='utf-8'><title>Review receipts</title>"
                             "<h1>Review receipts</h1><p>Recorded local intake; not a live service.</p>")
                stream.write("<p>" + html.escape(str(counts)) + "</p>")
                stream.write("<p>Artifact: " + html.escape(monitor.identity) + "</p>")
                stream.write("<p>Cursor: " + str(cursor["offset"]) + "; pause: " +
                             html.escape(str(cursor["paused"])) + "</p>")
                stream.write("<table><tr><th>Offset</th><th>Event</th><th>Outcome</th><th>Evidence</th><th>Raw SHA-256</th></tr>")
                for row in rows:
                    stream.write("<tr>" + "".join("<td>"+html.escape(str(row[k]))+"</td>"
                                                 for k in ("offset", "event_id", "kind", "payload", "raw_digest"))+"</tr>")
                stream.write("</table>")
    finally:
        monitor.close()
