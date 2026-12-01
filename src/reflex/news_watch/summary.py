"""Portfolio-wide rollup shared by the HTML and Markdown briefs."""

from __future__ import annotations


def portfolio_overview(cases) -> dict:
    weights = {}
    factor_positions = {}
    factor_items = {}
    categories = {}
    priorities = {}

    for group in cases:
        _, finding = group[0]
        payload = finding.payload
        category = payload["category"]
        priority = str(payload["priority"])
        categories[category] = categories.get(category, 0) + 1
        priorities[priority] = priorities.get(priority, 0) + 1
        item_factors = set()
        for position in payload["positions"]:
            symbol = position["symbol"]
            weights[symbol] = abs(position["weight_pct"])
            for factor in position["factors"]:
                factor_positions.setdefault(factor, set()).add(symbol)
                item_factors.add(factor)
        for factor in item_factors:
            factor_items[factor] = factor_items.get(factor, 0) + 1

    themes = [
        {
            "name": name,
            "symbols": sorted(symbols),
            "grossWeightPct": sum(weights[symbol] for symbol in symbols),
            "reviewItems": factor_items.get(name, 0),
        }
        for name, symbols in factor_positions.items()
    ]
    themes.sort(key=lambda theme: (-theme["grossWeightPct"], theme["name"]))

    lead = None
    if cases:
        article, finding = cases[0][0]
        payload = finding.payload
        lead = {
            "reviewId": finding.event_id,
            "title": article.payload["headline"],
            "category": payload["category"],
            "priority": payload["priority"],
            "symbols": [position["symbol"] for position in payload["positions"]],
            "grossWeightPct": payload["gross_weight_pct"],
            "question": payload["questions"][0] if payload["questions"] else "",
        }

    return {
        "reviewItems": len(cases),
        "positionCount": len(weights),
        "grossWeightPct": sum(weights.values()),
        "categories": categories,
        "priorities": priorities,
        "topFactors": themes[:3],
        "lead": lead,
    }
