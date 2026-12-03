import json

import pytest

from reflex.auto_ontology_bridge import OntologyBindingError, approve, prepare, score


pytest.importorskip("auto_ontology", reason="optional NVIDIA Auto Ontology checkout is not installed")


def test_pinned_auto_ontology_metadata_to_approved_reflex_reaction(tmp_path):
    candidate = prepare(tmp_path)
    assert candidate["status"] == "staged"
    assert candidate["auto_ontology"]["version"] == "1.3.0"
    assert candidate["auto_ontology"]["catalog_tables"] == 2
    assert candidate["auto_ontology"]["catalog_columns"] == 7
    assert candidate["auto_ontology"]["source_foreign_keys"] == 1
    assert candidate["stale_ontology_change_rejected"] is True
    assert "manually supplied" in candidate["manual_ontology"]
    with pytest.raises(PermissionError, match="separately approved"):
        score(tmp_path)

    approval = approve(tmp_path)
    assert approval["status"] == "approved"
    report = score(tmp_path)
    assert report["holdout_events_scored"] == 8
    assert report["review_flags"] == 3
    assert report["llm_calls"] == 0
    assert report["external_actions"] is False
    assert all(row["reaction_run_id"] and row["observation_id"] for row in report["results"])

    ontology_path = tmp_path / "manual-ontology.json"
    changed = json.loads(ontology_path.read_text())
    changed["version"] = "2"
    ontology_path.write_text(json.dumps(changed))
    with pytest.raises(OntologyBindingError, match="ontology digest changed"):
        score(tmp_path)
