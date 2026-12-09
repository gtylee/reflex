"""Exercise actual canonical ontology functions on unfamiliar raw local data."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import socket
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from reflex.ontology_sources import profile_sources, materialize_hypothesis
from reflex.ontology_discovery import OntologyProposal, profile_summary, validate_proposal
from standalone_monitor.ontology import main
from standalone_monitor.runtime import verified_reflex_bundle


def fixture(root):
    stations = root / "stations.csv"
    readings = root / "readings.jsonl"
    keys = ["STATION-private-X7", "STATION-private-Y8", "STATION-private-Z9"]
    stations.write_text("station_id,area\n" + "\n".join(
        f"{key},{area}" for key, area in zip(keys, ["north", "east", "west"])) + "\n")
    rows = [dict(reading_id=f"R{i}", station_id=keys[i % 3],
                 captured_at=f"2026-01-01T0{i}:00:00Z",
                 humidity_pct=None if i == 4 else 40 + i,
                 target_humidity_pct=50) for i in range(6)]
    readings.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return stations, readings, keys


def mapping(hypothesis):
    def field(source, meaning):
        return {"source_field": source, "meaning": meaning,
                "evidence": "Observed physical column; meaning proposed for review, not inferred truth."}
    return {
        "ontology_id": "greenhouse-review", "ontology_version": "proposed-1",
        "entities": [
            {"entity_id": "station", "label": "Station lookup", "source_table": "stations",
             "table_evidence": "Sample station key is unique in the lookup.",
             "fields": {"key": field("station_id", "Station key"),
                        "area": field("area", "Recorded area label")}},
            {"entity_id": "reading", "label": "Humidity reading", "source_table": "readings",
             "table_evidence": "Each sampled physical reading has a unique reading_id.",
             "fields": {"key": field("reading_id", "Reading key"),
                        "station_key": field("station_id", "Proposed station reference"),
                        "time": field("captured_at", "Recorded capture time"),
                        "humidity": field("humidity_pct", "Recorded humidity percentage"),
                        "target": field("target_humidity_pct", "Recorded target percentage")}},
        ],
        "derived_measures": [
            {"measure_id": "humidity_margin", "entity_id": "reading",
             "label": "Recorded target less observed humidity",
             "source_fields": ["humidity_pct", "target_humidity_pct"],
             "formula_description": "Subtract recorded humidity from recorded target when both present.",
             "evidence": "Both physical percentage columns are mapped; missing values require abstention."}
        ],
        "relationships": [
            {"relationship_id": "reading_station", "from_entity": "reading",
             "from_semantic_field": "station_key", "to_entity": "station",
             "to_semantic_field": "key", "hypothesis_id": hypothesis.hypothesis_id,
             "meaning": "Tentative reading-to-station mapping; require reviewer confirmation.",
             "evidence": hypothesis.evidence}
        ],
        "open_questions": [],
    }


class OntologyTests(unittest.TestCase):
    def invoke(self, workspace, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = main(["--workspace", str(workspace), "--dataset-id", "greenhouse", *map(str,args)])
            except SystemExit as exc:
                code = exc.code
        return code, json.loads(out.getvalue()) if out.getvalue() else {}, err.getvalue()

    def test_real_multitable_profile_mapping_replay_and_explicit_approval(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stations, readings, keys = fixture(root)
            workspace = root / "ontology"
            # This path is local: no socket creation or model provider is allowed.
            with patch.object(socket, "socket", side_effect=AssertionError("network denied")), \
                 patch("reflex.chat_providers.CodexCliChat.reply", side_effect=AssertionError("external model denied")), \
                 patch("reflex.chat_providers.OpenAIResponsesChat.reply", side_effect=AssertionError("external model denied")):
                bundle = profile_sources([stations, readings], sample_limit=6)
                tables = {t.name: t for t in bundle.catalog.tables}
                self.assertEqual({name:t.source_rows_seen for name,t in tables.items()},
                                 {"stations":3,"readings":6})
                self.assertIn("station_id", tables["stations"].primary_key_candidates)
                self.assertIn("reading_id", tables["readings"].primary_key_candidates)
                fields = {f.name:f for f in tables["readings"].fields}
                self.assertEqual(fields["humidity_pct"].null_count,1)
                self.assertEqual(fields["captured_at"].timestamp_parse_count,6)
                self.assertEqual(fields["humidity_pct"].unit_hint,"percent")
                relation = next(r for r in bundle.catalog.relationship_hypotheses if
                                (r.from_table,r.from_field,r.to_table,r.to_field)==
                                ("readings","station_id","stations","station_id"))
                self.assertEqual(relation.status,"hypothesis_only")
                self.assertEqual(relation.proposed_cardinality,"many-to-one")
                self.assertEqual(relation.source_match_rate,1.0)
                self.assertEqual(relation.target_unique_rate,1.0)
                self.assertEqual(relation.source_distinct,3)
                self.assertEqual(len(materialize_hypothesis(bundle,relation.hypothesis_id)),6)
                safe = json.dumps(profile_summary(bundle.catalog))
                self.assertNotIn(str(root),safe)
                self.assertTrue(all(key not in safe for key in keys))
                proposal = mapping(relation)
                self.assertEqual(validate_proposal(OntologyProposal.model_validate(proposal),bundle.catalog),
                                 {"reading_station":"many-to-one"})

                code, profiled, _ = self.invoke(workspace,"profile",stations,readings,"--sample-limit","6")
                self.assertEqual(code,0)
                self.assertEqual(profiled["status"],"first_seen")
                self.assertEqual(profiled["catalog"]["source_fingerprint"],bundle.catalog.source_fingerprint)
                self.assertEqual(profiled["catalog"]["relationship_hypotheses"],[
                    row.model_dump(mode="json") for row in bundle.catalog.relationship_hypotheses])
                # Reject a malformed mapping, then prove different proposal bytes
                # cannot replay the previous rejected authoring result.
                path = root / "proposal.json"
                bad = deepcopy(proposal)
                bad["entities"][1]["fields"]["humidity"]["source_field"] = "invented_column"
                path.write_text(json.dumps(bad))
                code, rejected, _ = self.invoke(workspace,"stage",path,"--goal","Review humidity observations")
                self.assertEqual(code,2)
                self.assertEqual(rejected["status"],"rejected")
                self.assertIn("unknown source field",rejected["reason"])
                path.write_text(json.dumps(proposal))
                code, staged, _ = self.invoke(workspace,"stage",path,"--goal","Review humidity observations")
                self.assertEqual(code,0)
                self.assertEqual(staged["status"],"staged")
                self.assertFalse(staged["active"])
                identity = staged["candidate_id"]
                candidate = json.loads((workspace/"candidates"/f"{identity}.json").read_bytes())
                self.assertEqual(candidate["source_derived_cardinalities"],{"reading_station":"many-to-one"})
                self.assertIn("hypothesis",candidate["relationship_truth_status"])
                self.assertEqual(candidate["provider_metadata"]["external_model_calls"],0)
                self.assertEqual(candidate["ontology"]["derived_measures"][0]["measure_id"],"humidity_margin")
                code, duplicate, _ = self.invoke(workspace,"stage",path,"--goal","Review humidity observations")
                self.assertEqual(code,0)
                self.assertEqual(duplicate["candidate_id"],identity)
                self.assertTrue(duplicate["duplicate_authoring_request"])
                code, _, error = self.invoke(workspace,"approve",identity)
                self.assertEqual(code,2)
                self.assertIn("requires successful dependent Reaction replay",error)
                code, replay, _ = self.invoke(workspace,"replay",identity)
                self.assertEqual(code,0)
                self.assertEqual(replay["status"],"passed")
                self.assertEqual(set(replay["dependent_reactions"]),{"fields","relationships"})
                code, validated, _ = self.invoke(workspace,"status")
                self.assertEqual(code,0)
                self.assertFalse(validated["safe_for_current_source"])
                code, approved, _ = self.invoke(workspace,"approve",identity)
                self.assertEqual(code,0)
                self.assertEqual(approved["status"],"approved")
                code, status, _ = self.invoke(workspace,"status")
                self.assertTrue(status["safe_for_current_source"])
                code, duplicate_profile, _ = self.invoke(workspace,"profile",stations,readings,"--sample-limit","6")
                self.assertTrue(duplicate_profile["duplicate"])
                # A source/schema change requires another reviewed mapping.
                stations.write_text(stations.read_text().replace("station_id,area","station_id,area,extra")
                    .replace(",north",",north,A").replace(",east",",east,B").replace(",west",",west,C"))
                code, changed, _ = self.invoke(workspace,"profile",stations,readings,"--sample-limit","6")
                self.assertEqual(code,0)
                self.assertEqual(changed["status"],"schema_changed")
                _, status, _ = self.invoke(workspace,"status")
                self.assertFalse(status["safe_for_current_source"])

    def test_actual_sqlite_foreign_keys_are_measured_not_claimed_as_semantics(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory)/"machines.db"
            with sqlite3.connect(db) as conn:
                conn.executescript("""
                CREATE TABLE machine(machine_id INTEGER PRIMARY KEY, label TEXT);
                CREATE TABLE sample(sample_id INTEGER PRIMARY KEY, machine_id INTEGER,
                    reading REAL, FOREIGN KEY(machine_id) REFERENCES machine(machine_id));
                INSERT INTO machine VALUES (1,'alpha'),(2,'beta');
                INSERT INTO sample VALUES (1,1,0.1),(2,2,0.2),(3,1,0.4);
                """)
            with patch.object(socket,"socket",side_effect=AssertionError("network denied")):
                bundle=profile_sources([db])
                relation=next(r for r in bundle.catalog.relationship_hypotheses if
                    (r.from_table,r.from_field,r.to_table,r.to_field)==
                    ("sample","machine_id","machine","machine_id"))
                self.assertEqual(relation.proposed_cardinality,"many-to-one")
                self.assertEqual(relation.status,"hypothesis_only")
                self.assertIn("declared database foreign key=True",relation.evidence)
                self.assertEqual(len(materialize_hypothesis(bundle,relation.hypothesis_id)),3)

    def test_new_canonical_modules_are_part_of_runtime_approval_digest(self):
        verified_reflex_bundle()
        original = Path.read_bytes
        def changed(path):
            data = original(path)
            return data + b"\n# changed canonical source\n" if path.name=="ontology_sources.py" else data
        with patch.object(Path,"read_bytes",changed):
            with self.assertRaisesRegex(ValueError,"diverges from pinned manifest"):
                verified_reflex_bundle()


if __name__ == "__main__":
    unittest.main()
