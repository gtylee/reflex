from reflex.workbench_detector_soak import run_detector_soak


def test_saved_profiles_score_approved_reactions_and_replay_evidence():
    result = run_detector_soak(("payment", "news", "taxi"))
    assert result["external_actions"] is False
    assert result["llm_calls_during_scoring"] == 0
    assert result["errors"] == []
    assert [item["profile"] for item in result["profiles"]] == ["payment", "news", "taxi"]
    for profile in result["profiles"]:
        assert profile["approved"] is True
        assert profile["events_scored"] == profile["source_rows"]
        assert profile["review_yield"] is not None
        assert profile["end_to_end_events_per_second"] > 0
        assert profile["peak_rss_bytes"] > 0
        assert len(profile["reaction_sha256"]) == 64
        assert len(profile["decision_sha256"]) == 64
        assert len(profile["evidence_sha256"]) == 64
        assert profile["persisted_source_events_after_restart"] == profile["source_rows"]
        assert profile["duplicate_replay_matches"] == profile["source_rows"]
        assert profile["duplicate_replay_insertions"] == 0
        assert profile["errors"] == []
