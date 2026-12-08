"""Adapt the fixed-rule audit to REFLEX's shared review renderer without fake fit data."""
from __future__ import annotations

from collections import Counter

from reflex.review_html import FeaturePresentation, ReviewDisplayContext, render_lens_review_html
from reflex.review_presentation import ReviewSummary
from reflex.review_visuals import DotComparison, DotRow, PartitionChart, FlowStage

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
    # The comparison is a real below-cutoff publisher in this same capture,
    # selected first by nearest record count. It is not a historical baseline.
    first = exemplars[0] if exemplars else None
    ordinary = sorted((_example(event, obs) for event, obs in clear),
        key=lambda x: (abs(x["total_records"]-(first["total_records"] if first else 10)),
                       -x["score"],x["subject"]))
    chosen = ordinary[0] if ordinary else None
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
    return audit, render_saved_report(audit)


def render_saved_report(audit: dict) -> str:
    """Read the archived display evidence without refitting, fetching or intake."""
    replay = audit["replay"]
    total, marked, source_total = (replay[k] for k in ("observation_count", "alert_count", "all_publisher_observations"))
    if source_total != total + replay["abstentions"] or not 0 <= marked <= total:
        raise ValueError("saved publisher coverage counters do not reconcile")
    groups = {row["group"]: row["row_count"] for row in replay["groups"]}
    first = next(iter(audit["flagged_examples"]), None)
    chosen = audit.get("same_capture_comparison")
    example_text = (f"{first['subject']}: {first['economic_records']}/{first['total_records']} tagged economics "
                    f"({first['score']:.1%}), above 50%.") if first else "No publisher met the fixed majority rule."
    normal_text = (f"Same capture: {chosen['subject']}: "
                   f"{chosen['economic_records']}/{chosen['total_records']} ({chosen['score']:.1%})."
                   if chosen else "No below-cutoff eligible example exists.")
    summary = ReviewSummary(
        purpose="Find publishers mainly covering economics in one GDELT release.",
        finding="Sparse publishers were not assessed, not negative results.",
        normal="Fixed illustrative majority rule: over half tagged economics. There is no historical baseline.",
        example=example_text + " " + normal_text,
        action="Check topics and tags; record your judgement.",
        limit="Coverage tags are not the probability of an economic event. No forecast.",
    )
    charts = []
    if first and chosen:
        charts.append(DotComparison("Economics-tagged records in the same release", (
            DotRow(first["subject"],first["economic_records"],first["total_records"]),
            DotRow(chosen["subject"],chosen["economic_records"],chosen["total_records"])),
            "Tagged economics","Other or untagged", "Each dot is one captured metadata record. Position is illustrative, not publication order; there is no historical baseline."))
    charts.append(PartitionChart("Which publisher captures could be assessed?", (
        FlowStage("Too sparse: not assessed",source_total-total),
        FlowStage("Assessed, not marked",total-marked),
        FlowStage("Marked for review",marked)), "All captured publisher labels; a sparse publisher is neither a positive nor a negative result."))
    context = ReviewDisplayContext(
        title="Which publishers focused on economics?",
        purpose=(f"One 15-minute GDELT release. {total} of {source_total} publishers had at least ten records; "
                 f"{source_total-total} were too sparse: not assessed, not negative results."),
        item_plural="assessed publisher captures", item_singular="publisher capture", charts=tuple(charts),
        normal_explanation=example_text + " " + normal_text + " There is no historical baseline.",
        reviewer_action="Check topics and tags; record your judgement.",
        caveat="Fixed illustrative majority rule, not the probability of an economic event. No forecast or automatic action.",
        review_intent="rule_review", reference_kind="same_capture", quick_summary=summary,
        group_labels={key:key for key in groups},
        group_explanation="Groups are record counts in this one release, not historical comparisons or publisher rankings.",
        group_investigation="Check record counts, missing theme tags and publisher mix before revising the review rule.",
        features={"economic_share": FeaturePresentation(
            title="Majority of coverage tagged economics",
            investigation=example_text + " " + normal_text + " Check coverage mix and tagging.",
            label="Economics-tagged coverage share", display_unit="%",
            units_per_display_unit=.01, decimals=1)},
    )
    # Keep the source-wide abstention count separate from eligible cases.
    display = dict(audit, workload_summary={
        "point_flags":marked, "eligible":total, "eligible_unit":"eligible publishers",
        "abstained":source_total-total, "abstained_label":"publishers not assessed (too sparse)",
    })
    return add_method_section(render_lens_review_html(display, context=context),audit)
