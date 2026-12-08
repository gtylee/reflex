"""Business display metadata for completed market-hour review."""
from dataclasses import replace
from math import isclose, log1p
from reflex.review_html import FeaturePresentation, ReviewDisplayContext
from reflex.review_technical import TechnicalReviewContext
from market_source import FEATURES, EUR, BTC

CONTEXT = ReviewDisplayContext(
    title="Which completed half-hours exceeded expected variability?",
    purpose="Review large realized variability residuals after each half-hour is complete. This is a forecast-error review, not an economic regime detector or prediction of future price direction.",
    item_plural="completed market hours", item_singular="market hour",
    normal_explanation="REFLEX learns separate historical EUR/USD and BTC/USDT patterns. It compares each completed second half-hour with its expected price variability; variability is shown in basis points (100 bp = 1%).",
    reviewer_action="Inspect the minute prices, missing data or session changes and relevant market news; record whether the review lead was useful. Do not trade from this flag.",
    caveat="A flag is a historical review lead, not a prediction of a future move, a market regime label or trading signal. EUR timestamps are source-clock labels with unknown timezone; the markets are not synchronized.",
    group_explanation="Each market has its own learned reference and error scale. The shared review cutoff is calibrated across all eligible completed hours, not forced to give equal rates.",
    group_investigation="Check each market's volatility environment and market-data coverage before changing the review budget.",
    review_intent="forecast_error_review", reference_kind="historical",
    group_labels={EUR:"EUR/USD (source clock)",BTC:"BTC/USDT (UTC)"},
    features={FEATURES[0]: FeaturePresentation(label="Second-half price variability",title="Unexpectedly high price variability",display_unit="bp",decimals=1,
                  investigation="Inspect the minute-by-minute prices and any documented news or data issue during this completed half-hour. Compare with the prior half-hour, not unrelated assets.")}
)


def _selection_explanation(report):
    """Expose the near-tie and actual measured cost, not the rounded ranking."""
    explanation = (
        "Three candidates are fit separately per market: a historical median, a ridge model "
        "using earlier-half variability and absolute movement, and that model plus one level-two "
        "signature feature. Selection loss is the equal-weighted average of each market's median "
        "absolute log1p(bp) prediction error. The signature's loss receives a predeclared "
        "1% multiplicative surcharge (times 1.01) for complexity, not a monetary cost. "
    )
    diagnostics = report["fit_diagnostics"]
    metrics = {row["candidate"]: row for row in diagnostics.get("candidate_comparison_and_cost", [])}
    if set(metrics) != {"median-v1", "context-v1", "signature-v1"}:
        return explanation + "Measured cost and held-back candidate comparisons are not recorded."
    median, context, signature = (metrics[key] for key in ("median-v1", "context-v1", "signature-v1"))
    raw = [row["selection_unpenalized_log_mae"] for row in (median, context, signature)]
    penalty = signature["selection_penalized_log_mae"]
    context_loss = context["selection_penalized_log_mae"]
    loss_improvement = 100*(1-raw[2]/raw[1])
    selected = report["candidate_selection"]["selected_candidate"].rsplit("@", 1)[-1]
    revision=diagnostics.get("staging_revision")
    explanation += (
        f"Measured selection losses before the surcharge: median {raw[0]:.6f}, "
        f"context {raw[1]:.6f}, signature {raw[2]:.6f}. Signature loss reduction is "
        f"{loss_improvement:.3f}%; its penalized loss is {penalty:.8f}, versus "
        f"context {context_loss:.8f} (difference {abs(context_loss-penalty):.8f}). "
        f"The current report uses {selected}. This is a tiny distinction, not established "
        "signature superiority. "
    )
    held = [row["heldback_balanced_log_mae"] for row in (median, context, signature)]
    uplift = 100*(1-held[2]/held[1])
    by_market = "; ".join(
        f"{series}: {100*(1-value/context['heldback_log_mae_by_market'][series]):+.2f}%"
        for series,value in sorted(signature["heldback_log_mae_by_market"].items())
    )
    costs = [1000*row["raw_score_latency"]["median_ms"] for row in (median, context, signature)]
    explanation += (
        f"Frozen held-back losses were {held[0]:.6f}, {held[1]:.6f}, {held[2]:.6f}, "
        f"respectively. Signature incremental error reduction: {uplift:+.2f}% pooled "
        f"({by_market}; negative means worse). Almost all of the median-to-signature "
        "gain is due to cheap earlier-context predictors. "
        f"Measured raw score medians: {costs[0]:.2f}/{costs[1]:.2f}/{costs[2]:.2f} µs per hour, "
        "excluding feature extraction and durable event writes. "
    )
    feature_cost = diagnostics.get("feature_extraction_cost", {})
    if feature_cost:
        timings = "; ".join(
            f"{market} {1000*row['baseline']['median_ms']:.2f}→{1000*row['signature']['median_ms']:.2f} µs"
            for market,row in feature_cost.items()
        )
        explanation += (
            f"Measured earlier-half extraction without→with signature: {timings}. "
            "The shared data contract records path area even for cheaper candidates; these timing "
            "tests isolate optional extraction work. "
        )
    if revision:
        explanation += (
            f"Original selection chose the signature by the tiny penalized margin. Its {revision['signature_flags']} "
            f"flags overlap {revision['shared_flags']} of the {revision['context_flags']} simple context flags: "
            f"{revision['signature_only']} additional signature-only flags. The lower-complexity context model "
            "is now staged for human review; this is a post-hoc decision on the archived holdout, not a fresh "
            "prospective validation or automatically approved live model. "
        )
    return explanation + "These are one-machine historical diagnostics, not investment results."


def _score_explanation(report):
    explanation = (
        "Expected log variability m comes from the selected model and its first-half context. "
        "Let s be the fitted robust residual scale; score = max(0, (log1p(observed bp) − m) / s). "
        "A higher value means the observed second-half variability was unexpectedly high relative "
        "to the chosen reference, not that the market is known to be abnormal. The entire one-sided "
        "score belongs to observed variability; context sets the reference and is not causal attribution. "
    )
    examples = report.get("flagged_examples_by_driver", [])
    if not examples:
        return explanation + "No flagged worked example is recorded."
    item = examples[0]
    observed = item["feature_values"][FEATURES[0]]
    expected_bp = item["reference_values"][FEATURES[0]]
    detail = item["reference_details"]
    expected = detail["log_expected"]
    scale = detail["log_residual_scale"]
    score, cutoff = item["score"], item["threshold"]
    recomputed = max(0., (log1p(observed)-expected)/scale)
    if (not isclose(log1p(expected_bp),expected,rel_tol=1e-9,abs_tol=1e-12)
        or not isclose(recomputed,score,rel_tol=1e-9,abs_tol=1e-12)
        or not score>cutoff):
        return explanation + "The saved worked-example inputs do not reconcile; inspect the audit."
    return explanation + (
        f"Worked example ({item['subject']}, {item['window_start']}): "
        f"observed {observed:.4f} bp, expected {expected_bp:.4f} bp. "
        f"log1p({observed:.4f}) = {log1p(observed):.6f}, m = {expected:.6f}, "
        f"s = {scale:.6f}. Therefore ({log1p(observed):.6f} − {expected:.6f}) "
        f"÷ {scale:.6f} = {score:.5f}, above cutoff {cutoff:.5f}. "
        "That is why it was flagged; the display is rounded, and exact inputs remain in the audit."
    )


def review_context(report):
    """Build visible explanations from the saved report; never refit or infer labels."""
    diag = report["fit_diagnostics"]
    profiles = diag.get("source_profile", [])
    profile_text = (
        f"The two inputs contain {sum(p['source_data_rows'] for p in profiles):,} minute rows; "
        f"the selected historical interval yields {sum(p['complete_review_windows'] for p in profiles):,} "
        "complete market-hour observations after excluding gaps and incomplete hours. "
        if profiles else ""
    )
    runtime = diag.get("runtime_replay", {})
    batches = runtime.get("batches", [])
    replay_text = (
        f"The recorded BAU rehearsal released {runtime['released_windows']:,} complete-hour events "
        f"in {len(batches)} batches; new review flags per release: "
        f"{'/'.join(str(batch['review_flags']) for batch in batches)}. "
        f"{runtime['duplicate_releases']} duplicate releases were suppressed, and every unique "
        "observation score, flag and evidence ID agreed with offline scoring. "
        f"Durable Reaction median {runtime['runtime_latency']['median_ms']:.2f} ms per event. "
        if batches and runtime["batch_reaction_agreement"] else ""
    )
    technical = TechnicalReviewContext(
        source_explanation=profile_text + (
            "Only the positive finite Close field is mapped. EUR's declared OHLC ordering "
            "is inconsistent; its timezone is unknown, so labels are only a source clock. "
            "BTC epoch and text timestamps agree. Require 60 consecutive distinct minutes; "
            "never fill closures or gaps. Context uses the first 30 closes and target the "
            "last 30 closes, each with 29 within-half log returns; omit the boundary return. "
            "The path-shape feature is one normalized-time/price antisymmetric signature "
            "area, retaining order information lost by the net move; not a deep model."
        ),
        split_explanation=(
            "Chronological source-calendar intervals: fit 1 Oct–1 Dec 2020, select 1–16 Dec, "
            "calibrate 16 Dec–18 Jan 2021, held back 18 Jan–1 Feb. Every interval is half-open. "
            "Fit and selection determine the model; after ranking, refit the winner using both "
            "earlier blocks. The calibration block sets only the cutoff. Save all fitted candidate "
            "packages before scoring the held-back block. No raw minute belongs to two windows."
        ),
        candidate_labels={
            "market.half-hour-variability@median-v1":"Historical median",
            "market.half-hour-variability@context-v1":"Context ridge (variability and move)",
            "market.half-hour-variability@signature-v1":"Context ridge plus signature area",
        },
        candidate_comparison=_selection_explanation(report),
        grouping_explanation=(
            "Fit and score EUR/USD and BTC/USDT independently: their baseline variability and "
            "residual scale differ, and their trading-day coverage is not synchronized. The "
            "candidate predicts second-half log variability from earlier context, never direction. "
            "Compare a flagged hour with an unflagged hour in the same market and similar fitted "
            "expectation; do not compare raw EUR and BTC basis-point movements indiscriminately."
        ),
        scaling_explanation=(
            "Transform the magnitude of each context feature with log1p; standardize using "
            "training-population means and standard deviations. Drop constant predictors. Solve "
            "ridge least squares with penalty 0.05 on coefficients, then recenter the intercept "
            "using the training median of target minus fitted feature term. The median candidate "
            "uses no predictors. Clip expected log variability at zero. Scale the residual using "
            "1.4826 times its training median absolute deviation. If residual spread is zero "
            "or the market is unknown, abstain rather than force a number."
        ),
        score_explanation=_score_explanation(report),
        cutoff_explanation=(
            "The pooled threshold is the empirical 98th percentile of calibration scores "
            "(higher order statistic); only strictly greater scores are flagged, so ties need "
            "not achieve the nominal 2% workload target. No later replay outcomes enter fitting "
            "or threshold estimation. "
        )+replay_text,
        limitations=(
            "This is one historical time split with unlabeled variability outcomes, not "
            "an independent economic-regime classification or anomaly truth. The candidate "
            "loss measures realized variability estimation from earlier context; the flag itself "
            "uses the completed hour. No precision/recall or future market-direction, volatility "
            "forecast, causation, strategy, trading or profitability claim follows. "
            "The BAU demo is recorded replay, not a live market connection."
        ),
        feedback_explanation=(
            "A reviewer should check each flagged path against minute evidence, same-market "
            "comparators and independent news/data quality. Record usefulness and reasons, "
            "then review a proposed version offline before changing the production lens. "
            "No fabricated human judgments, automatic retraining, runtime model calls or external actions."
        ),
    )
    context = replace(CONTEXT,technical=technical)
    revision=diag.get("staging_revision")
    if revision:
        context=replace(context,material_finding=(
            f"Simple recent context flagged {revision['context_flags']} completed hours. "
            f"All {revision['signature_flags']} signature flags were already captured "
            f"({revision['signature_only']} additional flags). Stage the cheaper candidate "
            "for review, not automatic approval."
        ))
    if report["candidate_selection"]["selected_candidate"].endswith("@median-v1"):
        context = replace(context,normal_explanation=(
            "REFLEX learns separate historical EUR/USD and BTC/USDT typical variability. "
            "It compares completed second half-hours with each market's historical median; "
            "variability is shown in basis points (100 bp = 1%)."
        ))
    return context
