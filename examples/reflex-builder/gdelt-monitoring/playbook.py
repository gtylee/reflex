"""Example-owned explanation: a fixed coverage rule today; a time-series plan later."""
from __future__ import annotations

from html import escape


def method_plan(report: dict) -> dict:
    # Actual rule evidence is separate from proposals that have never been run.
    return {
        "status": "one release; historical model selection and calibration not run",
        "observed_rule": "p = k/n, where k is the count of ECON_ tagged records and n is all records for that publisher in this release. Abstain if n < 10; review if 2k > n. At exactly half, do not review.",
        "meaning": "This is a share of news metadata records, not the probability of an economic event, market movement, or an article being correct.",
        "why_not_more_models": (
            "We have many publishers but only one point in time. A high share may simply reflect a business publisher "
            "with a different editorial mix, not a change from its normal coverage. A cluster built across these "
            "publishers would describe their differences today; it cannot establish unusual change. Neither a "
            "statistical forecast nor a machine-learning detector has a time-separated training or test period, "
            "so there is no measured winner. The simple majority rule is a transparent demonstration, not a learned threshold."
        ),
        "candidates_not_run": [
            {"candidate":"Historical median", "purpose":"Start cheap: compare this share to the same measured topic in comparable past releases, with a robust typical value and spread."},
            {"candidate":"Time-of-day and weekday baseline", "purpose":"Try only after several comparable cycles: publishing volume varies by hour and weekday, so compare like with like."},
            {"candidate":"Publisher-specific reference", "purpose":"Try only with repeat observations and sufficient support for each publisher. Sparse publishers use a disclosed pooled comparison or abstain."},
            {"candidate":"Groups of similar publishers", "purpose":"Consider only after repeat historical profiles. Form groups from past publishing patterns available before scoring, not from the new share being judged."},
            {"candidate":"Rolling baseline / lightweight model", "purpose":"Consider gradual changes in typical coverage only if a simpler historical baseline systematically misses a pattern. Compare on the same later training data, not this receipt."},
        ],
        "history_requirements": [
            "Collect multiple weeks of complete releases using the same GKG fields, exact tag definition and source grain. Eight to twelve weeks is an illustrative starting point, not an adequacy guarantee.",
            "Check timestamp coverage, gaps and late releases. Keep missing batches and missing themes distinct from a true zero count; preserve the record denominator and source mix. Syndication and correlated reporting make counts dependent.",
            "Start with a pooled median and robust spread; if comparing publisher or calendar groups, require enough repeated comparable observations and keep sparse groups separate. Zero measured spread is a decision to document, never an arbitrary scale.",
            "Choose daily/hourly or release resolution before fitting. Keep chronological blocks separate: fit earlier releases, compare candidates on later training releases, freeze and calibrate separately, then evaluate a later untouched block. Do not split publishers from the same release into past and future.",
            "Set a review-workload budget only with enough eligible calibration observations. At a nominal 2% rate, 50 eligible observations give only one possible tail slot; many more across independent comparable periods are needed for a useful cutoff. A future review count is not accuracy.",
        ],
        "future_validation": (
            "Compare candidates on the same earlier training blocks, using out-of-time prediction error and review workload. "
            "Prefer the cheapest rule or baseline that does the job. Validate a frozen cutoff on untouched later periods; save source coverage, "
            "eligible and abstained counts, flagged/unflagged examples and stability by publisher and time. Exact anomaly accuracy and "
            "forecast skill require independent outcomes or human labels, which this release does not provide."
        ),
        "next_bau_not_built": [
            "Use the upstream release manifest to enumerate complete 15-minute archives in order; bind each to its timestamp and digest. Store the last fully processed manifest entry in a durable cursor.",
            "On restart, compare the manifest with the cursor, catch up any missed releases in order, verify archived source identity before scoring, and preserve missing/late/revised releases as explicit states.",
            "Advance the release cursor only after all aggregate observations and decisions commit durably. An identical release/publisher identity is a retry; a changed digest or schema stops for review instead of silently rewriting evidence.",
            "Monitor feed freshness, last successful release, backlog size, errors and abstentions. A human reviews the queue and records feedback against the exact rule version and observation. Changes require a new version and explicit approval.",
        ],
        "next_bau_status": "Proposed manifest/catch-up connector only. The existing demo proves local file/topic checkpointing for held-back records; it does not poll a live feed or implement upstream manifest catch-up.",
        "feedback": "A human can record a useful/not useful/needs-context judgement and rationale against the exact observation and rule digest. No judgement or calibration labels were invented.",
    }


def _text(value) -> str:
    return escape(str(value), quote=True)


def _list(items) -> str:
    return "<ul>" + "".join(f"<li>{_text(value)}</li>" for value in items) + "</ul>"


def method_html(report: dict) -> str:
    plan = report["time_series_playbook"]
    examples = report.get("flagged_examples", [])
    match = report.get("same_capture_comparison")
    worked = ""
    if examples:
        example = examples[0]
        k,n = example["economic_records"],example["total_records"]
        if example["score"] != k/n or not (n>=10 and 2*k>n):
            raise ValueError("saved majority example does not match the actual rule")
        worked = (f'<div class="worked-example"><h3>What a flag means</h3>'
                  f'<p>{_text(example["subject"])}: {k} of {n} records were tagged economics.</p>'
                  f'<p class="formula">{k} ÷ {n} = {k/n:.1%} · above 50% → review.</p>')
        if match:
            k2,n2 = match["economic_records"],match["total_records"]
            if match["score"] != k2/n2 or not (n2>=10 and 2*k2<=n2):
                raise ValueError("saved below-cutoff example disagrees with its rule")
            worked += (f'<p>Same-release comparison: {_text(match["subject"])}.</p>'
                       f'<p class="formula">{k2} ÷ {n2} = {k2/n2:.1%} · at or below 50% → no flag.</p>')
        worked += "<p>These are observed coverage shares, not event probabilities or estimates of what is normal over time.</p></div>"
    candidates = "".join(f"<li><b>{_text(row['candidate'])}</b>: {_text(row['purpose'])} "
                         '<span class="workflow-tag">Not run</span></li>'
                         for row in plan["candidates_not_run"])
    return (
        '<section class="technical" id="time-series-method"><p class="eyebrow">Method · time-series playbook</p>'
        '<h2>Why did REFLEX not try more models yet?</h2>'
        f'<p>{_text(plan["why_not_more_models"])}</p>'
        '<h3>The actual rule, in plain English</h3>'
        f'<p>{_text(plan["observed_rule"])}</p>{worked}'
        '<h3>What would we try if more history were available?</h3>'
        '<p>Not results from this demo. These are candidate comparisons, in order of complexity.</p>'
        f'<ul class="workflow-derived">{candidates}</ul>'
        '<h3>What makes a fair historical test?</h3>'+_list(plan["history_requirements"]) +
        f'<p>{_text(plan["future_validation"])}</p>'
        '<h3>Next step: the actual GDELT manifest and catch-up</h3>'
        '<p><b>Plan only — not built or live.</b></p>'+_list(plan["next_bau_not_built"]) +
        f'<p class="caveat">{_text(plan["next_bau_status"])}</p>'
        f'<p>{_text(plan["feedback"])}</p></section>')
