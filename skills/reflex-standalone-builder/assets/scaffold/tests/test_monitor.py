import json
import tempfile
import unittest
from pathlib import Path

from standalone_monitor.demo import TemperatureLens, generate, analyze, point_observation, definition_documents
from standalone_monitor.runtime import Monitor, Limits, digest, canonical, implementation

class AccumulatorLens(TemperatureLens):
    name = "test.accumulator.1"

    def observe(self, event, model, state):
        total = state.get("total", 0) + event.attributes["temperature"]
        return point_observation(self, event, total, {"total": total}, {"total": total})


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        generate(self.root)
        self.source = self.root / "holdout.jsonl"
        self.spec, self.approval, self.db = [self.root / name for name in ("spec.json","approved","state.db")]
        analyze(self.root / "training.jsonl", self.source, self.spec)
        self.approval.write_text(digest(self.spec.read_bytes()))

    def monitor(self, limits=Limits()):
        m = Monitor(self.db, self.source, self.spec, self.approval, TemperatureLens(), limits)
        self.addCleanup(m.close)
        return m

    def append(self, row):
        with self.source.open("a") as f:
            f.write(json.dumps(row) + "\n")

    def kinds(self, m):
        return [row[0] for row in m.db.execute("SELECT kind FROM receipts ORDER BY offset")]

    def test_replay_batch_and_restart(self):
        m = self.monitor()
        self.assertEqual(m.consume(2), "batch complete")
        offset = m.cursor()["offset"]
        with self.assertRaises(RuntimeError):
            m.consume(1, fault=lambda: (_ for _ in ()).throw(RuntimeError("simulated failure")))
        self.assertEqual(m.cursor()["offset"], offset)
        other = self.monitor()
        other.consume()
        # Independent reference: direct median and absolute deviations on raw values.
        from statistics import median
        reference = median(json.loads(r)["temperature"] for r in (self.root/"training.jsonl").read_text().splitlines())
        expected = ["review" if abs(json.loads(r)["temperature"] - reference) >= 4 else "normal"
                    for r in self.source.read_text().splitlines()]
        self.assertEqual(self.kinds(other), expected)
        self.assertEqual(other.consume(), "waiting for complete record")
        review = other.db.execute("SELECT offset FROM receipts WHERE kind='review'").fetchone()[0]
        other.review(review,"confirmed", reason="measurement checked", reviewer_context="local reviewer")
        other.review(review,"uncertain", reason="awaiting evidence")
        self.assertEqual([x[0] for x in other.db.execute("SELECT revision FROM feedback ORDER BY revision")], [1,2])
        records = other.db.execute("SELECT * FROM feedback ORDER BY revision").fetchall()
        receipt = other.db.execute("SELECT * FROM receipts WHERE offset=?", (review,)).fetchone()
        self.assertEqual(records[0]["reason"], "measurement checked")
        self.assertEqual(records[0]["reviewer_context"], "local reviewer")
        self.assertEqual(records[1]["reason"], "awaiting evidence")
        self.assertTrue(all(r["artifact"] == other.identity and r["receipt_digest"] == digest(canonical(dict(receipt)))
                            and r["recorded_utc"].endswith("+00:00") for r in records))
        with self.assertRaises(ValueError):
            other.review(review, "confirmed", reason="x"*4097)
        with self.assertRaises(ValueError):
            other.review(0, "confirmed")
        self.assertEqual(other.db.execute("SELECT count(*) FROM feedback").fetchone()[0], 2)

    def test_duplicate_conflict_late_schema_partial(self):
        m = self.monitor()
        m.consume()
        row = json.loads(self.source.read_text().splitlines()[-1])
        self.append(row)
        self.append({"id":"late","timestamp":0,"temperature":20})
        self.append({"id":"tie","timestamp":11,"temperature":20})
        with self.source.open("a") as f: f.write('{"id":"partial"')
        m.consume()
        self.assertEqual(self.kinds(m)[-3:], ["duplicate","quarantine","normal"])
        raw_bytes = self.source.read_bytes()
        for receipt in m.db.execute("SELECT * FROM receipts"):
            self.assertEqual(receipt["raw_digest"], digest(raw_bytes[receipt["offset"]:receipt["next_offset"]]))
        before = m.cursor()["offset"]
        with self.source.open("a") as f: f.write(',"timestamp":12,"temperature":20}\n')
        m.consume()
        self.assertGreater(m.cursor()["offset"], before)
        self.append({"id":row["id"],"timestamp":row["timestamp"],"temperature":99})
        self.assertIn("conflicting", m.consume())
        self.assertIn("conflicting", self.monitor().consume())

    def test_schema_and_approval(self):
        m = self.monitor()
        m.consume()
        self.append({"unrecognized":1})
        old = m.cursor()["offset"]
        self.assertIn("schema", m.consume())
        self.assertEqual(m.cursor()["offset"], old)
        self.approval.write_text("bad")
        with self.assertRaises(ValueError): self.monitor()

    def test_bounds(self):
        m = self.monitor(Limits(records=2))
        self.assertIn("capacity", m.consume())
        self.assertEqual(len(self.kinds(m)), 2)

    def test_stateful_lens_and_state_limit(self):
        lens = AccumulatorLens()
        spec = {"version": 1, "lens": lens.name, "implementation": implementation(lens),
                "model": {}, "threshold": 50, **definition_documents(lens, ("temperature",), "sensor.measurement")}
        self.spec.write_bytes(canonical(spec))
        self.approval.write_text(digest(self.spec.read_bytes()))
        limits = Limits(state_bytes=32)
        m = Monitor(self.db, self.source, self.spec, self.approval, lens, limits)
        self.addCleanup(m.close)
        m.consume(2)
        previous = m.cursor()["state"]
        with self.assertRaises(RuntimeError):
            m.consume(1, fault=lambda: (_ for _ in ()).throw(RuntimeError("failure")))
        self.assertEqual(m.cursor()["state"], previous)
        m.consume()
        self.assertEqual(json.loads(m.cursor()["state"]), {"total": 112})
        self.assertEqual(self.kinds(m), ["normal","normal","review","review","review"])
        tiny = Monitor(self.root/"tiny.db", self.source, self.spec, self.approval,
                       lens, Limits(state_bytes=2))
        self.addCleanup(tiny.close)
        self.assertIn("state limit", tiny.consume())
        self.assertEqual(tiny.cursor()["offset"], 0)

    def test_changed_artifact_even_if_approved(self):
        m = self.monitor()
        m.consume(1)
        spec = json.loads(self.spec.read_bytes())
        spec["threshold"] = 17
        self.spec.write_bytes(canonical(spec))
        self.approval.write_text(digest(self.spec.read_bytes()))
        self.assertIn("artifact changed", m.consume())
        with self.assertRaises(ValueError):
            self.monitor()

    def test_revocation(self):
        m = self.monitor()
        self.approval.write_text("bad")
        self.assertIn("approval invalid", m.consume())
        self.assertEqual(len(self.kinds(m)), 0)

if __name__ == "__main__":
    unittest.main()
