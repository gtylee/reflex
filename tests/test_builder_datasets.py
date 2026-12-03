import csv
import math
from datetime import datetime, timedelta, timezone

import pytest

from reflex.builder import DeterministicChat
from reflex.builder_datasets import DatasetBuilderSession


def taxi_csv(path, count=6000):
    start = datetime(2014, 7, 1, tzinfo=timezone.utc)
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("timestamp", "value"))
        for index in range(count):
            at = start + timedelta(minutes=30 * index)
            value = 10000 + 7000 * math.sin(2 * math.pi * (at.hour * 2 + at.minute // 30) / 48)
            value += 2000 * math.sin(2 * math.pi * at.weekday() / 7)
            writer.writerow((at.strftime("%Y-%m-%d %H:%M:%S"), round(value + 11000, 2)))


def test_dataset_builder_refinement_approval_and_new_event_score(tmp_path):
    source = tmp_path / "taxi.csv"
    taxi_csv(source)
    session = DatasetBuilderSession.load("nyc-taxi", source, DeterministicChat())
    first = session.propose(goal="Review unusually quiet taxi demand",
                            rationale="Large drops may need manual investigation")
    assert first["split_counts"]["holdout"] > 0
    correction_id = session.holdout_rows[0][3][0]
    with pytest.raises(ValueError, match="approval"):
        session.score_new(session.holdout_rows[0][0])

    revised = session.refine(review_rate=.005,
        reviewer_context="Queue fewer, more extreme demand drops.",
        event_ids=(correction_id,), evidence_refs=(correction_id,))
    assert revised["version"] == first["version"] + 1
    assert revised["revision_candidate"]["status"] == "replayed_pending_approval"
    assert revised["revision_candidate"]["event_ids"] == [correction_id]
    saved = session.approve(tmp_path / "approved.json")

    restored = DatasetBuilderSession.load_approved(saved, DeterministicChat())
    event = {"event_id": "new-taxi", "event_time": "2015-02-01T12:00:00+00:00",
             "attributes": {"passengers": 0}}
    scored = restored.score_new(restored.feature_row_for_event(event))
    assert scored["is_anomaly"] is True
    assert restored.version == 2


def test_dataset_builder_rejects_corrections_without_source_evidence(tmp_path):
    source = tmp_path / "taxi.csv"
    taxi_csv(source)
    session = DatasetBuilderSession.load("nyc-taxi", source, DeterministicChat())
    session.propose(goal="Review unusually quiet taxi demand",
                    rationale="Large drops may need manual investigation")
    with pytest.raises(ValueError, match="event IDs and evidence"):
        session.refine(review_rate=.005, reviewer_context="Narrow review volume.")
