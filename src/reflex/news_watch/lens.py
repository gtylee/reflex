"""Versioned, deterministic exposure mapping and manager review questions."""

from __future__ import annotations

from hashlib import sha256
import json
import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, model_validator

from reflex.contracts.reactions import FunctionRef, ReactionDefinition, ReactionNode
from reflex.core.models.events import Event, ObservationEvent, stable_id
from reflex.registry import FunctionSpec

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ConfigRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Factor(ConfigRecord):
    terms: list[Text] = Field(min_length=1)
    why_it_matters: Text
    review: Text


class Holding(ConfigRecord):
    symbol: Text
    name: Text
    weight_pct: FiniteFloat
    aliases: list[Text] = Field(default_factory=list)
    factors: list[Text] = Field(default_factory=list)


class Portfolio(ConfigRecord):
    name: Text
    holdings: list[Holding] = Field(min_length=1)
    factors: dict[Text, Factor] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_positions(self):
        symbols = set()
        for h in self.holdings:
            if h.symbol.upper() in symbols or h.weight_pct == 0:
                raise ValueError(f"expected a unique, nonzero position for {h.symbol}")
            unknown = set(h.factors) - self.factors.keys()
            if unknown:
                raise ValueError(f"{h.symbol} refers to undefined factors {sorted(unknown)}")
            symbols.add(h.symbol.upper())
        return self

    @property
    def fingerprint(self) -> str:
        return sha256(json.dumps(self.model_dump(), sort_keys=True).encode()).hexdigest()


# Priority is a review policy. Each question identifies what could change the position thesis.
CATALYSTS = (
    ("Credit and liquidity", ("default", "defaults", "bankruptcy", "insolvency", "downgrade", "refinancing", "liquidity crisis"),
     "Check the next maturity, available liquidity and the size of any refinancing gap.", 3),
    ("Earnings and guidance", ("earnings", "guidance", "profit warning", "outlook cut", "results", "profit forecast"),
     "Compare the reported change with the estimates in the investment case. Which revenue or margin assumption needs revisiting?", 2),
    ("Regulation and policy", ("regulator", "antitrust", "sanctions", "tariffs", "tariff", "export controls", "export restrictions", "lawsuit"),
     "Check the effective date and the share of revenue or costs within scope.", 2),
    ("Corporate action", ("acquisition", "merger", "takeover", "buyback", "dividend", "spin-off"),
     "Check the announced terms, funding, approvals and timing against the position thesis.", 2),
    ("Operations and supply", ("outage", "recall", "shutdown", "strike", "supply disruption"),
     "Check which operations are affected, for how long, and whether inventory or insurance offsets the disruption.", 2),
    ("Management change", ("CEO change", "steps down", "resigns", "names CEO", "new CEO"),
     "Confirm the succession terms and whether the incoming management has changed the capital allocation plan.", 2),
)
REF = FunctionRef(function_id="watch-portfolio-exposure", version="1.3", kind="lens")
PORTFOLIO_STATE = "operational:watch_portfolio"
KNOWLEDGE_STATE = "knowledge:news-watch-knowledge"


def _review_plan(category: str, questions: list[str]) -> dict:
    verify = {
        "Credit and liquidity": "Check the company filing or lender notice; confirm maturities, available liquidity and any refinancing gap.",
        "Earnings and guidance": "Compare the reported result or guidance with consensus and the assumptions in the investment case.",
        "Regulation and policy": "Verify the primary regulator or government notice, then check scope, effective date and affected revenue or costs.",
        "Corporate action": "Verify the announcement and terms; check financing, approvals and expected completion dates.",
        "Operations and supply": "Confirm affected products or sites, expected duration, inventory buffers and any insurance offsets.",
        "Management change": "Confirm the succession details and whether capital allocation or strategy has changed.",
        "Factor exposure": "Confirm the event and trace its transmission through the configured portfolio factor.",
    }.get(category, "Confirm the reported fact against a primary company, regulator or government source.")
    thesis = " ".join(questions) or "Check whether the issuer catalyst changes a key assumption in the position thesis."
    return {
        "mode": "rules_based_screen",
        "status": "awaiting_manager",
        "steps": [
            {"id": "verify_source", "title": "Verify the reported fact", "detail": verify},
            {"id": "test_thesis", "title": "Test the portfolio thesis", "detail": thesis},
            {"id": "size_sensitivity", "title": "Size the portfolio sensitivity", "detail": "Use current market data and the approved risk model. Gross position weight is exposure context, not an estimated price move or P&L."},
            {"id": "set_follow_up", "title": "Set a follow-up", "detail": "If the event is confirmed and material, record the watchpoint, owner and review date. The watcher does not place trades."},
        ],
        "boundary": "The watcher screened feed text and mapped configured portfolio rules. It has not verified primary documents, checked market or consensus data, or calculated scenario P&L.",
    }


def contains(text: str, term: str, *, exact_case: bool = False) -> bool:
    return re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, 0 if exact_case else re.I) is not None


def assess(event: Event, snapshot: dict) -> list[ObservationEvent]:
    portfolio = Portfolio.model_validate(snapshot[PORTFOLIO_STATE])
    headline = event.payload["headline"]
    text = headline + "\n" + event.payload["description"]
    factor_terms = {name: next((t for t in sorted(f.terms, key=len, reverse=True) if contains(text, t)), None)
                    for name, f in portfolio.factors.items()}
    exposures = []
    for holding in portfolio.holdings:
        alias = next((a for a in (holding.name, *holding.aliases) if contains(text, a)), None)
        symbol = holding.symbol
        # Require a cashtag or exchange prefix for ambiguous one- and two-letter tickers.
        tokens = [f"${symbol}", f"NYSE:{symbol}", f"NASDAQ:{symbol}"]
        if len(symbol) >= 3 and symbol.isupper():
            tokens.append(symbol)
        direct = alias or next((t for t in tokens if contains(text, t, exact_case=True)), None)
        factors = {f: factor_terms[f] for f in holding.factors if factor_terms[f]}
        if direct or factors:
            exposures.append({"symbol": symbol, "weight_pct": holding.weight_pct,
                              "direct_term": direct, "factors": factors})
    if not exposures:
        return []
    category, review, priority = next(
        ((name, prompt, level) for name, terms, prompt, level in CATALYSTS if any(contains(headline, t) for t in terms)),
        ("Issuer mention", "", 0),
    )
    direct = any(e["direct_term"] for e in exposures)
    factors = [f for f in portfolio.factors if any(f in e["factors"] for e in exposures)]
    if factors and (not direct or priority == 0):
        category = "Factor exposure"
        priority = 1
    questions = ([review] if review and direct else []) + [portfolio.factors[f].review for f in factors]
    review_plan = _review_plan(category, questions) if priority > 0 else None
    # Include the versioned knowledge state in finding identity so a replay
    # after an approved correction can append a revised finding without mutating
    # the previous audit record.
    knowledge = snapshot.get(KNOWLEDGE_STATE, {})
    knowledge_digest = sha256(json.dumps(knowledge, sort_keys=True).encode()).hexdigest()
    observation = ObservationEvent(
        event_id=stable_id(REF.ref, portfolio.fingerprint, event.event_id, knowledge_digest),
        event_type="observation.portfolio_news_review", event_time=event.event_time,
        entity_ids=tuple(e["symbol"] for e in exposures), source=f"lens:{REF.ref}",
        parent_event_ids=(event.event_id,), lens_id=REF.function_id, lens_version=REF.version,
        subject=portfolio.name, provenance={"portfolio_sha256": portfolio.fingerprint},
        payload={"review": priority > 0, "category": category, "priority": priority,
                 "positions": exposures, "questions": questions,
                 "factor_context": [portfolio.factors[f].why_it_matters for f in factors],
                 "gross_weight_pct": sum(abs(e["weight_pct"]) for e in exposures),
                 "review_plan": review_plan},
    )
    # Reviewer knowledge is exact-headline, portfolio-scoped, and date-bounded.
    # It changes only the local review queue; it never suppresses the source event.
    for correction in knowledge.get("corrections", []):
        if (correction.get("status") == "approved"
                and correction.get("decision") == "suppress_review"
                and correction.get("condition") == "exact_headline"
                and correction.get("exact_headline") == headline
                and correction.get("scope", {}).get("portfolio_sha256") == portfolio.fingerprint
                and correction.get("valid_from", "9999") <= event.event_time.date().isoformat()
                <= correction.get("valid_until", "0000")):
            payload = dict(observation.payload)
            payload.update({"review": False, "category": "Reviewer-suppressed story",
                            "priority": 0, "questions": [], "review_plan": None,
                            "reviewer_feedback_id": correction.get("feedback_id")})
            observation = observation.model_copy(update={"payload": payload})
            break
    return [observation]


def news_functions() -> tuple[FunctionSpec, ...]:
    return (FunctionSpec(REF, assess, description="Map news to held issuers and configured factor exposures."),)


def definition(portfolio: Portfolio) -> ReactionDefinition:
    # Runtime caches runs by reaction/version/trigger. A changed book gets a fresh assessment.
    return ReactionDefinition(
        reaction_id=f"portfolio_news_watch/{portfolio.fingerprint}", version=REF.version,
        subscriptions=("news.feed_article",), state_requirements=(PORTFOLIO_STATE, KNOWLEDGE_STATE),
        nodes=(ReactionNode(node_id="review", function=REF, accepts_event_types=("news.feed_article",)),),
    )
