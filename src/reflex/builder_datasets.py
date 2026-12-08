"""Dataset adapters for the review-first Builder workflow.

The adapters reuse the candidate lenses and source readers from the worked
examples. They normalize records and keep source-specific feature definitions
outside ``reflex.core``.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .core import build_lens_package, load_lens_package
from .core.models.features import EventWindowFeatures
from .review import build_lens_review_report


ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples" / "reflex-builder"
DATASETS = {"nyc-taxi", "office-temperature", "bpi2017"}
DEFAULT_REVIEW_RATES = {"nyc-taxi": .01, "office-temperature": .05, "bpi2017": .02}


def _load_example(name: str, folder: str):
    """Load an example module with its local ``lens.py`` on the import path."""
    directory = EXAMPLES / folder
    sys.path.insert(0, str(directory))
    previous_lens = sys.modules.pop("lens", None)
    try:
        spec = importlib.util.spec_from_file_location(f"reflex_builder_{name}", directory / f"{name}.py")
        if spec is None or spec.loader is None:
            raise ImportError(f"cannot load Builder example adapter {name}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        if "spec" in locals() and spec is not None:
            sys.modules.pop(spec.name, None)
        sys.modules.pop("lens", None)
        if previous_lens is not None:
            sys.modules["lens"] = previous_lens
        sys.path.pop(0)


def _taxi(path: Path):
    mod = _load_example("lens", "taxi")
    points = []
    with path.open(newline="") as stream:
        for record in csv.DictReader(stream):
            at = datetime.strptime(record["timestamp"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
            count = float(record["value"])
            source_id = f"nyc_taxi/{at:%Y-%m-%d %H:%M}"
            points.append((mod.feature_row(at, count, source_id), at, {"passengers": count}, (source_id,)))
    points.sort(key=lambda row: row[1])
    split = datetime(2014, 11, 1, tzinfo=UTC)
    train = [point for point in points if point[1] < split]
    holdout = [point for point in points if point[1] >= split]
    return mod, points, train, holdout


def _temperature(path: Path):
    mod = _load_example("lens", "temperature")
    points = []
    with path.open(newline="") as stream:
        for record in csv.DictReader(stream):
            at = datetime.strptime(record["timestamp"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
            value = float(record["value"])
            source_id = f"office/{at:%Y-%m-%dT%H}"
            points.append((mod.feature_row(at, value, source_id), at, {"temperature": value}, (source_id,)))
    points.sort(key=lambda row: row[1])
    train = [point for point in points if point[1] < datetime(2014, 1, 1, tzinfo=UTC)]
    holdout = [point for point in points if point[1] >= datetime(2014, 1, 1, tzinfo=UTC)]
    return mod, points, train, holdout


def _bpi(path: Path):
    build = _load_example("build", "bpi2017")
    lens = _load_example("lens", "bpi2017")
    rows, (event_count, outcome_count) = build.collect_cases(path)
    fit, selection, calibration, holdout = build.temporal_blocks(rows)
    # The case's completion time and input evidence are carried as normalized
    # event records; outcome activities are absent from the feature vectors.
    points = []
    for row in rows:
        at = row.window_end
        source_ids = tuple(row.supporting_event_ids)
        event = {"event_id": row.subject, "event_time": at.isoformat(), "attributes": dict(row.feature_values),
                 "event_type": "bpi2017.completed_application", "evidence_ids": list(source_ids)}
        points.append((row, at, event["attributes"], source_ids, event))
    fit_ids = {row.subject for row in fit}
    selection_ids = {row.subject for row in selection}
    cal_ids = {row.subject for row in calibration}
    holdout_ids = {row.subject for row in holdout}
    return lens, points, [p for p in points if p[0].subject in fit_ids | selection_ids | cal_ids], \
        [p for p in points if p[0].subject in holdout_ids], {"source_events": event_count,
        "outcome_status_events_excluded": outcome_count, "fit_count": len(fit),
        "selection_count": len(selection), "calibration_count": len(calibration)}


@dataclass
class DatasetBuilderSession:
    """Review, fit, replay, approve, and version a real-data example lens."""

    dataset: str
    source: Path
    model: Any
    rows: list[tuple]
    train_rows: list[tuple]
    holdout_rows: list[tuple]
    adapter: Any
    metadata: dict[str, Any]
    goal: str = ""
    rationale: str = ""
    review_rate: float | None = None
    version: int = 0
    package: Any = None
    report: dict[str, Any] | None = None
    approved: bool = False
    revision_candidate: dict[str, Any] | None = None

    @classmethod
    def load(cls, dataset: str, source: str | Path, model: Any):
        path = Path(source)
        if not path.is_file():
            raise FileNotFoundError(path)
        if dataset == "nyc-taxi":
            adapter, rows, train, holdout = _taxi(path)
            meta = {"unit": "passengers per half-hour", "label_status": "NAB anomaly windows are not individual event labels."}
        elif dataset == "office-temperature":
            adapter, rows, train, holdout = _temperature(path)
            meta = {"unit": "source sensor units per hour", "label_status": "NAB supplies one broad incident window, not point labels."}
        elif dataset == "bpi2017":
            adapter, rows, train, holdout, meta = _bpi(path)
            meta.update(unit="completed loan application process profile",
                        label_status="No independent anomaly labels; no precision or recall can be measured.")
        else:
            raise ValueError(f"unsupported dataset {dataset!r}; choose {', '.join(sorted(DATASETS))}")
        if len(train) < 20 or not holdout:
            raise ValueError("source must provide at least 20 pre-holdout rows and a later holdout")
        return cls(dataset, path, model, rows, train, holdout, adapter, meta,
                   review_rate=DEFAULT_REVIEW_RATES[dataset])

    def propose(self, *, goal: str, rationale: str, review_rate: float | None = None):
        review_rate = self.review_rate if review_rate is None else review_rate
        if len(goal.strip()) < 8 or len(rationale.strip()) < 8:
            raise ValueError("goal and rationale must each explain the review purpose")
        if not 0 < review_rate < .5:
            raise ValueError("review_rate must be between 0 and 0.5")
        self.goal, self.rationale, self.review_rate = goal, rationale, review_rate
        if self.dataset == "bpi2017":
            fit_count = self.metadata["fit_count"]
            selection_count = self.metadata["selection_count"]
            calibration_count = self.metadata["calibration_count"]
            fit_rows = [p[0] for p in self.train_rows[:fit_count]]
            selection_rows = [p[0] for p in self.train_rows[fit_count:fit_count + selection_count]]
            calibration_rows = [p[0] for p in self.train_rows[fit_count + selection_count:fit_count + selection_count + calibration_count]]
            candidates = self.adapter.CANDIDATES
        else:
            # Preserve equal-time records together; the reused example split is
            # chronological and leaves the final source period unseen.
            train = self.train_rows
            n = len(train)
            fit_rows = [p[0] for p in train[:int(n * .70)]]
            selection_rows = [p[0] for p in train[int(n * .70):int(n * .88)]]
            calibration_rows = [p[0] for p in train[int(n * .88):]]
            candidates = self.adapter.CANDIDATES
        fp = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.package = build_lens_package(fit_rows=fit_rows, selection_rows=selection_rows,
            calibration_rows=calibration_rows, candidates=candidates, goal=goal,
            calibration_rate=review_rate, source_fingerprint=fp,
            feature_metadata=getattr(self.adapter, "FEATURE_METADATA", None))
        self.version += 1
        self.approved = False
        holdout_features = [p[0] for p in self.holdout_rows]
        observations = self.package.score(holdout_features)
        points = []
        for item, observation in zip(self.holdout_rows, observations, strict=True):
            point_id = item[0].subject if self.dataset == "bpi2017" else item[3][0]
            points.append({"event_id": point_id, "event_time": item[1].isoformat(),
                           "score": observation.value["score"], "threshold": observation.value["threshold"],
                           "is_anomaly": observation.value["is_anomaly"],
                           # Keep all alert lineage; add evidence to one normal
                           # comparison example below to keep large process logs compact.
                           "evidence_ids": list(item[3]) if observation.value["is_anomaly"] else [],
                           "details": dict(observation.value)})
        flags = [point for point in points if point["is_anomaly"]]
        positives = sorted(points, key=lambda p: p["score"], reverse=True)
        negatives = [p for p in points if not p["is_anomaly"]]
        normal_example = negatives[0] if negatives else None
        if normal_example is not None:
            index = next(i for i, point in enumerate(points) if point is normal_example)
            normal_example["evidence_ids"] = list(self.holdout_rows[index][3])
        workload: dict[str, Any]
        if self.dataset == "nyc-taxi":
            build = _load_example("build", "taxi")
            cases = build.flag_cases([{"time": datetime.fromisoformat(p["event_time"]),
                                      "score": p["score"], "source_id": p["event_id"]}
                                     for p in flags])
            workload = {"flagged_points": len(flags), "review_cases": len(cases),
                        "policy": "consecutive flagged half-hours are grouped into one case",
                        "cases": cases}
        elif self.dataset == "office-temperature":
            runner = _load_example("run", "temperature")
            review_points = [{"time": datetime.fromisoformat(p["event_time"]), "score": p["score"],
                              "direction": p["details"].get("direction"),
                              "observed": p["details"].get("observed"),
                              "expected": p["details"].get("expected"), "source_id": p["event_id"]}
                             for p in points]
            cases = runner.review(review_points, self.package.threshold)
            workload = {"flagged_points": len(flags), "candidate_cases": len(cases),
                        "queued_cases": sum(case["queued"] for case in cases),
                        "suppressed_cases": sum(not case["queued"] for case in cases),
                        "weekly_case_limit": runner.LIMIT,
                        "policy": "first three case openings per Monday-Sunday source-clock week enter review",
                        "cases": cases}
        else:
            workload = {"candidate_cases": len(flags), "queued_cases": len(flags),
                        "policy": "each completed application is one review case",
                        "cases": [{"opened": p["event_time"], "queued": True,
                                   "evidence": p["evidence_ids"], "event_id": p["event_id"]}
                                  for p in flags]}
        self.report = {"dataset": self.dataset, "version": self.version, "goal": goal,
            "rationale": rationale, "review_rate": review_rate,
            "authoring_provider": type(self.model).__name__,
            "authoring_model": getattr(self.model, "model", None),
            "source_sha256": fp, "source_rows": len(self.rows),
            "split_counts": {"fit": len(fit_rows), "selection": len(selection_rows),
                              "calibration": len(calibration_rows), "holdout": len(points)},
            "candidate": self.package.manifest["candidate_ref"],
            "selection_metric": self.package.manifest["selection_metric"],
            "threshold": self.package.threshold,
            "calibration_alerts": self.package.manifest["calibration_alert_count"],
            "holdout_alerts": len(flags), "review_workload": workload,
            "label_status": self.metadata["label_status"],
            "dataset_metadata": self.metadata,
            "examples": {"flagged": positives[0] if flags else None,
                         "unflagged": negatives[0] if negatives else None},
            "holdout_predictions": points,
            "review_report": build_lens_review_report(self.package, observations),
            "evidence_warning": "Scores are review leads. No anomaly labels were supplied to the authoring workflow."}
        return self.report

    def refine(self, *, review_rate: float | None = None, reviewer_context: str | None = None,
               event_ids: tuple[str, ...] = (), evidence_refs: tuple[str, ...] = (),
               scope: str = "heldout-review", valid_until: str | None = None):
        if self.report is None:
            raise ValueError("propose and replay before refining")
        revised_rate = self.review_rate if review_rate is None else review_rate
        if reviewer_context is not None:
            if not event_ids or not evidence_refs:
                raise ValueError("human correction needs linked event IDs and evidence references")
            known_events = {point[0].subject for point in self.rows}
            known_evidence = {source_id for point in self.rows for source_id in point[3]}
            known_events.update(known_evidence)
            if set(event_ids) - known_events or set(evidence_refs) - known_evidence:
                raise ValueError("correction event or evidence reference is absent from the supplied source")
            if not scope.strip():
                raise ValueError("correction scope must be explicit")
            valid_from = min(point[1] for point in self.rows)
            valid_to = datetime.fromisoformat(valid_until.replace("Z", "+00:00")) if valid_until else max(
                point[1] for point in self.rows)
            if valid_to.tzinfo is None or valid_to < valid_from:
                raise ValueError("correction valid-until must be timezone-aware and on/after valid-from")
            # Conversational model may clarify or classify the note, but it
            # cannot emit code; the fitted candidates remain a fixed library.
            response = self.model.reply([{"role": "user", "content":
                "Summarize this reviewer correction for a review-only detector. Do not propose code or labels: " + reviewer_context}])
            if not response.strip():
                raise ValueError("reviewer correction could not be summarized")
            self.rationale += " Reviewer context: " + reviewer_context.strip()
            summary = (response.strip() if type(self.model).__name__ != "DeterministicChat" and len(response.strip()) >= 8
                       else "No usable model summary; reviewer context is preserved verbatim.")
            self.revision_candidate = {"context": reviewer_context.strip(), "summary": summary,
                "dataset": self.dataset, "source_sha256": hashlib.sha256(self.source.read_bytes()).hexdigest(),
                "event_ids": list(event_ids), "evidence_refs": list(evidence_refs), "scope": scope,
                "valid_from": valid_from.isoformat(), "valid_until": valid_to.isoformat(),
                "provenance": "human reviewer supplied in local Builder CLI",
                "candidate_policy": {"review_rate": revised_rate}, "status": "replayed_pending_approval"}
        report = self.propose(goal=self.goal, rationale=self.rationale, review_rate=revised_rate)
        if self.revision_candidate is not None:
            report["revision_candidate"] = self.revision_candidate
        return report

    def approve(self, path: str | Path):
        if self.report is None:
            raise ValueError("propose and replay a lens before approval")
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        package_path = target.with_name(target.stem + f".v{self.version}.lens.json")
        self.package.save(package_path)
        output = {**self.report, "approved": True, "approved_at": datetime.now(UTC).isoformat(),
                  "lens_package": package_path.name, "safety": "review-only; no external actions"}
        if self.revision_candidate is not None:
            output["revision_candidate"] = {**self.revision_candidate, "status": "approved",
                                            "approved_with_version": self.version}
        target.write_text(json.dumps(output, indent=2, default=str) + "\n")
        self.approved = True
        return target

    def score_new(self, row: EventWindowFeatures):
        if not self.approved:
            raise ValueError("explicit approval is required before scoring new events")
        return dict(self.package.score([row])[0].value)

    @classmethod
    def load_approved(cls, config_path: str | Path, model: Any):
        config = Path(config_path)
        record = json.loads(config.read_text())
        if record.get("approved") is not True or record.get("safety") != "review-only; no external actions":
            raise ValueError("configuration is not approved and review-only")
        dataset = record["dataset"]
        if dataset == "nyc-taxi":
            adapter = _load_example("lens", "taxi")
        elif dataset == "office-temperature":
            adapter = _load_example("lens", "temperature")
        elif dataset == "bpi2017":
            adapter = _load_example("lens", "bpi2017")
        else:
            raise ValueError(f"unsupported saved dataset profile {dataset!r}")
        package_path = config.parent / record["lens_package"]
        package = load_lens_package(package_path, adapter.CANDIDATES)
        session = cls(dataset, config, model, [], [], [], adapter, record.get("dataset_metadata", {}),
                      goal=record["goal"], rationale=record["rationale"],
                      review_rate=record["review_rate"], version=record["version"],
                      package=package, report=record, approved=True)
        return session

    def feature_row_for_event(self, event: dict[str, Any]) -> EventWindowFeatures:
        at = datetime.fromisoformat(str(event["event_time"]).replace("Z", "+00:00"))
        if at.tzinfo is None:
            raise ValueError("new event timestamp must include a timezone")
        attrs = event.get("attributes", {})
        event_id = str(event["event_id"])
        if self.dataset == "nyc-taxi":
            return self.adapter.feature_row(at, float(attrs["passengers"]), event_id)
        if self.dataset == "office-temperature":
            return self.adapter.feature_row(at, float(attrs["temperature"]), event_id)
        from datetime import timedelta
        required = self.adapter.FEATURES
        if set(required) - set(attrs):
            raise ValueError(f"BPI process case requires numeric features: {', '.join(required)}")
        return EventWindowFeatures(subject=event_id, window_start=at,
            window_end=at + timedelta(microseconds=1),
            feature_values={name: float(attrs[name]) for name in required},
            supporting_event_ids=tuple(event.get("evidence_ids", (event_id,))),
            event_count=len(event.get("evidence_ids", (event_id,))), cohort="completed-application")


__all__ = ["DatasetBuilderSession", "DATASETS", "DEFAULT_REVIEW_RATES"]
