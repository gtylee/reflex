"""Adapt the fixed-rule audit to REFLEX's shared review renderer without fake fit data."""
from __future__ import annotations

from collections import Counter

from reflex.review_html import FeaturePresentation, ReviewDisplayContext, render_lens_review_html

from lens import LENS_ID, POLICY, policy_digest, version
from dashboard import ontology_display, bau_display, add_method_section
from playbook import method_plan


def _group(payload: dict) -> str:
    return "10–19 records" if payload["record_count"] < 20 else "20+ records"


def _example(event, observed: dict) -> dict:
    return {
        "observation_id": observed["event_id"], "subject": observed["payload"]["publisher"],
        "group": _group(observed["payload"]), "window_start": event.attributes["window_start"],
        "window_end": event.event_time.isoformat(), "supporting_event_ids": [event.event_id],
        "raw_record_ids": list(event.provenance["record_ids"]), "reason": observed["payload"]["reason"],
        "score": observed["payload"]["economic_share"], "threshold": POLICY["share_cutoff"],
        "feature_values": {"economic_share": observed["payload"]["economic_share"]},
        "economic_records": observed["payload"]["economic_records"],
        "total_records": observed["payload"]["record_count"],
        # No historical "typical" value exists. Never populate that field.
        "reference_values": None, "reference_label": None,
    }


def make_report(events, observed, profile: dict, replay: dict, ontology: dict) -> tuple[dict, str]:
    eligible = [(event, result) for event, result in zip(events, observed, strict=True)
                if not result["payload"]["abstained"]]
    flags = [(event, result) for event, result in eligible if result["payload"]["review"]]
    clear = [(event, result) for event, result in eligible if not result["payload"]["review"]]
    total, marked = len(eligible), len(flags)
    groups = Counter(_group(result["payload"]) for _, result in eligible)
    flagged_groups = Counter(_group(result["payload"]) for _, result in flags)
    exemplars = sorted((_example(event, obs) for event, obs in flags), key=lambda x: -x["score"])
    # Select a genuine same-capture comparison, but do not invent a historical
    # peer. Different support cohort avoids the renderer's historical-peer copy.
    first = exemplars[0] if exemplars else None
    ordinary = sorted((_example(event, obs) for event, obs in clear),
        key=lambda x: (abs(x["total_records"]-(first["total_records"] if first else 10)),
                       -x["score"],x["subject"]))
    chosen = ordinary[0] if ordinary else None
    opposite = [row for row in ordinary if not first or row["group"] != first["group"]]
    example_text = (f"{first['subject']} had {first['economic_records']} of {first['total_records']} records tagged economics "
                    f"({first['score']:.1%}); above our fixed 50% rule.") if first else "No publisher met the fixed majority rule."
    normal_text = (f"In the same 15-minute release, {chosen['subject']} had "
                   f"{chosen['economic_records']} of {chosen['total_records']} ({chosen['score']:.1%}). "
                   if chosen else "No below-cutoff eligible example exists. ")
    audit = {
        "report_format": "reflex.rule-review.v1",
        "lens": {"lens_id": LENS_ID, "lens_version": version(),
                 "policy_sha256": policy_digest(), "goal": POLICY["goal"],
                 "fitted_package": False, "approval": "local demonstration only; human approval pending"},
        "source_fingerprint": profile["source_archive_sha256"],
        "feature_metadata": [{
            "name": "economic_share", "unit": "fraction of GKG records",
            "label": "Share of records tagged economics",
            "description": "Unique source-labelled GKG records with any ECON_ legacy theme divided by all its GKG records in the same release.",
            "source_recipe": "GKG 2.1 Themes; split on semicolon; exact ECON_ prefix; one count per record; missing themes untagged.",
        }],
        "data_splits": {"fit": None, "selection": None, "calibration": None,
                        "replay": {"release": profile["release_timestamp_utc"], "time_windows": 1}},
        "candidate_selection": {"metric": None, "status": "not possible: one complete release only",
                                "selected_candidate": "fixed-majority-policy", "candidates": []},
        "fit_diagnostics": {"support": profile, "policy": POLICY,
                            "state": "no historical state; count aggregation once at release; constant-time rule per aggregate",
                            "zero_spread": "not applicable; no fitted distribution",
                            "history": "No time-separated comparable releases supplied; no historical data fabricated."},
        "calibration": {"requested_pooled_rate": None, "actual_alert_count": None,
                        "row_count": 0, "groups": [], "status": "not calibrated"},
        "replay": {"observation_count": total, "alert_count": marked,
                   "observed_alert_rate": marked/total if total else 0.,
                   "all_publisher_observations": len(events), "abstentions": len(events)-total,
                   "groups": [{"group": key, "row_count": count, "alert_count": flagged_groups[key],
                               "observed_alert_rate": flagged_groups[key]/count}
                              for key, count in sorted(groups.items())],
                   "stream_evidence": replay},
        "flag_drivers": {"attributed_flag_count": marked, "unattributed_flag_count": 0,
                         "semantics": "Single-feature deterministic predicate; not causal attribution.",
                         "features": [{"feature": "economic_share", "principal_flag_count": marked}]},
        "flagged_examples_by_driver": ([{"principal_driver": "economic_share", **first}] if first else []),
        "flagged_examples": exemplars,
        "unflagged_examples": ordinary[:3],
        "same_capture_comparison": chosen,
        "comparable_unflagged_examples": [],
        "reviewer_verdicts": [],
        "limitations": [
            "Single previously recorded GKG release, not a live feed or timed forecast. No historical typical value, calibration or labelled accuracy.",
            "GKG tags measure captured reporting, not economic activity, market movement, sentiment or source truth.",
            "Publisher labels and document IDs are source metadata; syndicated/duplicate news and coverage selection can affect counts.",
            "No individual article content, locations, people or claims are retained in this demonstration.",
            "Rule is illustrative; human usability and approval remain pending. No production deployment.",
        ],
    }
    audit["ontology"] = ontology_display(ontology,profile)
    audit["bau"] = bau_display(replay,observed)
    audit["time_series_playbook"] = method_plan(audit)
    # If the only clear sample shares the flag cohort, the historical renderer
    # must not describe it as a historical comparison. Its actual value remains
    # visible here, and the complete unflagged evidence is saved in JSON.
    display = dict(audit)
    # Shared renderer's historical-peer copy is not suitable for the
    # same-capture comparison. Keep the exact same-volume example visible
    # in the context and show a separately retained different-cohort record
    # in the generic unflagged audit card.
    display["unflagged_examples"] = opposite[:1] if first else ordinary[:1]
    context = ReviewDisplayContext(
        title="Who focused on economics news?",
        purpose=(f"GDELT monitors news worldwide. One 15-minute release contains {profile['row_count']:,} records, "
                 f"{profile['economic_record_count']} tagged economics. "
                 f"{total} of {len(events)} publishers had at least ten records. "
                 f"{len(events)-total} were too sparse: not assessed, not negative results."),
        item_plural="assessed publisher captures", item_singular="publisher capture",
        normal_explanation=example_text + " " + normal_text + "There is no historical baseline.",
        reviewer_action="Check whether editorial focus or the tagging explains the high share. Record a human judgement; do not take automatic action.",
        caveat="Fixed illustrative majority rule, not a learned detector. The share of tagged coverage is not the probability of an economic event. No forecast.",
        group_explanation="These size groups show the number of records in this one release. They are not learned clusters, historical comparisons or publisher rankings.",
        group_investigation="Check record counts, missing theme tags and publisher mix before revising the review rule.",
        features={"economic_share": FeaturePresentation(
            title="Majority of coverage tagged economics",
            investigation=example_text + " Check the source categorisation and coverage mix.",
            label="Economics-tagged coverage share", display_unit="%",
            units_per_display_unit=.01, decimals=1)},
    )
    return audit, add_method_section(render_lens_review_html(display, context=context),audit)
