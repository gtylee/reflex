"""Business display metadata for completed market-hour review."""
from reflex.review_html import FeaturePresentation, ReviewDisplayContext
from market_source import FEATURES

CONTEXT = ReviewDisplayContext(
    title="When did market prices start moving unusually?",
    purpose="Review completed historical market hours where prices moved more sharply in the second half-hour than the earlier context and historical comparisons suggested.",
    item_plural="completed market hours", item_singular="market hour",
    normal_explanation="REFLEX learns separate historical EUR/USD and BTC/USDT patterns. It compares each completed second half-hour with its expected price variability; variability is shown in basis points (100 bp = 1%).",
    reviewer_action="Inspect the minute prices, missing data or session changes and relevant market news; record whether the review lead was useful. Do not trade from this flag.",
    caveat="A flag is a historical review lead, not a prediction of a future move, a market regime label or trading signal. EUR timestamps are source-clock labels with unknown timezone; the markets are not synchronized.",
    group_explanation="Each market has its own learned reference and error scale. The shared review cutoff is calibrated across all eligible completed hours, not forced to give equal rates.",
    group_investigation="Check each market's volatility environment and market-data coverage before changing the review budget.",
    features={FEATURES[0]: FeaturePresentation(label="Second-half price variability",title="Unexpectedly high price variability",display_unit="bp",decimals=1,
                  investigation="Inspect the minute-by-minute prices and any documented news or data issue during this completed half-hour. Compare with the prior half-hour, not unrelated assets.")}
)
