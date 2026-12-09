"""Verify local canonical source and actual canonical builder serving parity."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from statistics import median

import reflex
from reflex.contracts import ReactionDefinition, SchemaRegistry
from reflex.core.models.lenses import Observation
from standalone_monitor.runtime import Monitor, canonical, digest
from standalone_monitor.shipping import ShippingLens, generate, analyze


class VendoredTests(unittest.TestCase):
    def test_local_source_and_manifest(self):
        root = Path(reflex.__file__).resolve().parent
        self.assertEqual(root, Path(__file__).resolve().parents[1]/"src"/"reflex")
        manifest = json.loads((root/"_vendor_manifest.json").read_bytes())
        actual = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
                  for folder in ("core", "contracts") for p in (root/folder).rglob("*.py")}
        self.assertEqual(actual, manifest["files"])
        # Import all core/contract modules; legacy dataset aliases are not requested.
        import importlib
        for name in actual:
            module = name.removesuffix(".py").replace("/",".").removesuffix(".__init__")
            importlib.import_module("reflex."+module)

    def test_shipping_end_to_end(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generate(root)
            source, artifact, approval, db = [root/x for x in
               ("holdout.jsonl","artifact.json","approved","data.db")]
            result = analyze(root/"training.jsonl",source,artifact)
            spec = json.loads(artifact.read_bytes())
            self.assertEqual(result["selected"],"delivery.carrier")
            self.assertEqual(result["review_count"],3)
            self.assertEqual(spec["model"]["fit_row_count"],20)
            self.assertEqual(spec["model"]["selection_row_count"],20)
            self.assertEqual(spec["model"]["calibration_row_count"],20)
            approval.write_text(digest(artifact.read_bytes()))
            m = Monitor(db,source,artifact,approval,ShippingLens(result["selected"]))
            try:
                m.consume(7)
            finally:
                m.close()
            m = Monitor(db,source,artifact,approval,ShippingLens(result["selected"]))
            try:
                m.consume()
                receipts = [json.loads(x[0]) for x in m.db.execute("SELECT payload FROM receipts ORDER BY offset")]
                self.assertEqual(receipts, result["predictions"])
                # Independent batch: medians by carrier, frozen strict cutoff.
                training = [json.loads(x) for x in (root/"training.jsonl").read_text().splitlines()][:40]
                test = [json.loads(x) for x in source.read_text().splitlines()]
                def days(row): return (row["delivered_utc"]-row["dispatched_utc"])/86400
                baselines = {c:median(days(r) for r in training if r["carrier"]==c) for c in ("A","B")}
                expected = [max(0,days(r)-baselines[r["carrier"]]) > spec["threshold"] for r in test]
                self.assertEqual([r["outcome"]=="review" for r in receipts], expected)
                for receipt in receipts:
                    observation = Observation.model_validate(receipt["observation"])
                    SchemaRegistry().validate("reflex.observation@1.0", observation.as_event().payload)
                    self.assertEqual(receipt["decision"]["observation_id"],observation.observation_id)
            finally:
                m.close()
            # Approval digest cannot bypass the fixed review-only Reaction gate.
            spec["reaction"]["permissions"] = ["external"]
            artifact.write_bytes(canonical(spec))
            approval.write_text(digest(artifact.read_bytes()))
            with self.assertRaises(ValueError):
                Monitor(root/"other.db",source,artifact,approval,ShippingLens(result["selected"]))
