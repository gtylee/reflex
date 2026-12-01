"""Self-contained browser edition of the portfolio brief."""

import base64
from functools import lru_cache
from importlib.resources import files
import json

from .source import PUBLISHERS
from .summary import portfolio_overview


def _source(article):
    return {
        "headline": article.payload["headline"], "time": article.event_time.isoformat(),
        "publisher": PUBLISHERS.get(article.source, article.source), "url": article.provenance["source_url"],
    }


def _excerpt(text, limit=480):
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


@lru_cache(maxsize=1)
def _template():
    assets = files(__package__).joinpath("page_assets")
    template = assets.joinpath("brief.html").read_text(encoding="utf-8")
    for marker, name, mime in (
        ("__SERIF__", "instrument-serif.ttf", "font/ttf"),
        ("__SANS__", "dm-sans.ttf", "font/ttf"),
        ("__SEMIBOLD__", "dm-sans-semibold.ttf", "font/ttf"),
        ("__PHOTO__", "financial-district.jpg", "image/jpeg"),
    ):
        content = base64.b64encode(assets.joinpath(name).read_bytes()).decode("ascii")
        template = template.replace(marker, f"data:{mime};base64,{content}")
    notices = "\n\n".join(assets.joinpath(name).read_text(encoding="utf-8")
                          for name in ("instrument-serif-OFL.txt", "dm-sans-OFL.txt"))
    return template.replace("__FONT_LICENSES__", notices)


def render_page(portfolio, now, hours, top, cases, mentions, article_count, new_count, coverage, feeds_with_data):
    items = []
    matched_symbols = set()
    for group in cases:
        article, finding = group[0]
        finding_data = finding.payload
        matched_symbols.update(p["symbol"] for p in finding_data["positions"])
        if len(items) < top:
            items.append({
                "title": article.payload["headline"], "category": finding_data["category"],
                "weight": finding_data["gross_weight_pct"], "positions": finding_data["positions"],
                "context": finding_data["factor_context"], "questions": finding_data["questions"],
                "priority": finding_data["priority"],
                "excerpt": _excerpt(article.payload.get("description", "")),
                "reviewId": finding.event_id,
                "reviewPlan": finding_data.get("review_plan") or {},
                "evidence": {"sourceEventId": article.event_id, "observationEventId": finding.event_id,
                             "lensId": finding.lens_id, "lensVersion": finding.lens_version},
                "sources": [_source(a) for a, _ in group],
            })
    data = {
        "portfolio": portfolio.name, "asOf": now.isoformat(), "hours": hours, "totalReviews": len(cases),
        "articles": article_count, "newEditions": new_count, "currentFeeds": feeds_with_data,
        "holdings": [{"symbol": h.symbol, "name": h.name, "weight": h.weight_pct, "factors": h.factors,
                      "matched": h.symbol in matched_symbols} for h in portfolio.holdings],
        "reviews": items, "coverage": coverage,
        "overview": portfolio_overview(cases),
        "mentions": [{**_source(a), "symbols": list(f.entity_ids)} for a, f in mentions],
    }
    # Feed text is inert JSON inside a script element, then textContent in the browser.
    encoded = json.dumps(data, ensure_ascii=True, allow_nan=False).replace("<", "\\u003c")
    return _template().replace("__BRIEF_DATA__", encoded)
