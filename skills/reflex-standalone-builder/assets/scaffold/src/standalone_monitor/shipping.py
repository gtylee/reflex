"""Generated domain example: unusually long completed deliveries.

Only this module knows shipment IDs, delivery durations, carriers and the
candidate model; core and contracts are byte-identical canonical REFLEX.
"""
from datetime import datetime, timezone, timedelta
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
import json

from reflex.contracts import NativeEvent
from reflex.core.models.features import EventWindowFeatures
from reflex.core import build_lens_package, load_lens_package
from .runtime import InvalidEvent, SchemaChange, canonical, digest, evaluate, implementation, Limits
from .demo import rows, definition_documents


class DurationCandidate:
    version = "1"
    feature_names = ("days",)
    metric_name = "mean_absolute_error_days"

    def __init__(self, grouped):
        self.grouped = grouped
        self.lens_id = "delivery.carrier" if grouped else "delivery.pooled"

    def fit(self, rows):
        pooled = median(r.feature_values["days"] for r in rows)
        groups = {r.cohort: median(x.feature_values["days"] for x in rows if x.cohort == r.cohort)
                  for r in rows} if self.grouped else {}
        return {"pooled": pooled, "groups": groups}

    def explain(self, model, row):
        return {"observed_days": row.feature_values["days"],
                "reference_days": model["groups"].get(row.cohort, model["pooled"]),
                "carrier": row.cohort, "reference_group": self.review_group(model, row)}

    def review_group(self, model, row):
        return row.cohort if row.cohort in model["groups"] else "pooled"

    def score(self, model, rows):
        return [max(0, x["observed_days"]-x["reference_days"]) for x in
                (self.explain(model,r) for r in rows)]

    def validation_loss(self, model, rows):
        return sum(abs(x["observed_days"]-x["reference_days"]) for x in
                   (self.explain(model,r) for r in rows))/len(rows)

    def encode(self, model): return model
    def decode(self, payload): return payload


def candidates():
    return [DurationCandidate(False), DurationCandidate(True)]


class ShippingLens:
    def __init__(self, name="delivery.carrier"):
        self.name = name
        self.cache = None

    def event(self, row):
        if set(row) != {"shipment_id","carrier","dispatched_utc","delivered_utc"}:
            raise SchemaChange("changed shipment schema")
        if not all(isinstance(row[k],str) and row[k] for k in ("shipment_id","carrier")):
            raise InvalidEvent("invalid shipment identity")
        if not all(type(row[k]) is int for k in ("dispatched_utc","delivered_utc")) or row["delivered_utc"] <= row["dispatched_utc"]:
            raise InvalidEvent("invalid time range")
        return NativeEvent(event_id=row["shipment_id"], event_type="shipment.completed",
                   event_time=datetime.fromtimestamp(row["delivered_utc"],timezone.utc),
                   entity_ids=(row["shipment_id"],), source="completed_shipments",
                   attributes={"carrier":row["carrier"], "dispatched_utc":row["dispatched_utc"]})

    def feature(self, event):
        start = datetime.fromtimestamp(event.attributes["dispatched_utc"],timezone.utc)
        return EventWindowFeatures(subject=event.entity_ids[0], window_start=start, window_end=event.event_time,
                   feature_values={"days":(event.event_time-start).total_seconds()/86400},
                   supporting_event_ids=(event.event_id,),event_count=1,cohort=event.attributes["carrier"])

    def observe(self,event,model,state):
        version = digest(canonical(model))
        if self.cache is None or self.cache[0] != version:
            with TemporaryDirectory() as tmp:
                path = Path(tmp)/"package.json"
                path.write_bytes(canonical(model))
                package = load_lens_package(path,candidates())
            if package.lens_id != self.name:
                raise ValueError("selected package differs from approved Lens")
            self.cache = (version,package)
        return self.cache[1].score([self.feature(event)])[0]


def analyze(training, holdout, output):
    adapter = ShippingLens()
    ref = [adapter.feature(adapter.event(r)) for r in rows(training)]
    test = [adapter.event(r) for r in rows(holdout)]
    if len(ref)<30 or not test or max(r.window_end for r in ref)>=min(e.event_time for e in test):
        raise ValueError("separate chronological training and holdout needed")
    split = len(ref)//3
    package = build_lens_package(fit_rows=ref[:split],selection_rows=ref[split:2*split],
              calibration_rows=ref[2*split:], candidates=candidates(),
              goal="Review completed shipments longer than comparable deliveries",
              calibration_rate=.1, source_fingerprint=digest(training.read_bytes()),
              feature_metadata=[{"name":"days","label":"Delivery duration","unit":"days",
                "description":"Elapsed days from dispatch to confirmed delivery",
                "source_recipe":"(delivered_utc - dispatched_utc) / 86400"}])
    lens = ShippingLens(package.lens_id)
    spec = {"version":1,"lens":lens.name,"implementation":implementation(lens),
            "model":package.manifest,"threshold":package.threshold,"comparator":">",
            **definition_documents(lens,("days",),"shipment.completed",package.version),
            "semantic":{"grain":"completed shipment","schema_version":"1",
                "known_at":"confirmed delivery; not an early warning",
                "fallback":"unseen carrier uses pooled reference",
                "holdout_sha256":digest(holdout.read_bytes())}}
    # The actual canonical fitted package is the definition; no fictitious SQL kind.
    del spec["definition"]
    output.write_bytes(canonical(spec))
    predictions = [json.loads(evaluate(lens,e,spec,{},Limits())[1]) for e in test]
    return {"artifact":digest(output.read_bytes()),"selected":package.lens_id,
            "reference_rows":len(ref),"holdout_rows":len(test),
            "review_count":sum(p["outcome"]=="review" for p in predictions),
            "predictions":predictions,"limitation":"synthetic; no incident labels"}


def generate(directory):
    directory.mkdir(parents=True,exist_ok=True)
    origin=datetime(2026,1,1,tzinfo=timezone.utc)
    for name, start, count in (("training",0,60),("holdout",60,20)):
        with (directory/(name+".jsonl")).open("x") as stream:
            for i in range(start,start+count):
                carrier="A" if i%2==0 else "B"
                days=(3 if carrier=="A" else 8)+(i%3-1)
                if i in (63,72,79): days+=7
                delivered=origin+timedelta(days=i+20)
                row={"shipment_id":f"S{i}", "carrier":carrier,
                     "delivered_utc":int(delivered.timestamp()),
                     "dispatched_utc":int((delivered-timedelta(days=days)).timestamp())}
                stream.write(json.dumps(row)+"\n")
