"""Shared business-display metadata and unit formatting for review reports."""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
import math
from typing import Any, Mapping

from .review_technical import TechnicalReviewContext


@dataclass(frozen=True)
class FeaturePresentation:
    """Domain-owned terminology and optional display-only unit conversion."""

    title: str
    investigation: str
    label: str = ""
    display_unit: str = ""
    units_per_display_unit: float = 1.0
    decimals: int = 1

    def __post_init__(self):
        if not math.isfinite(self.units_per_display_unit) or self.units_per_display_unit <= 0:
            raise ValueError("display conversion must be positive and finite")
        if not 0 <= self.decimals <= 6:
            raise ValueError("display decimals must be between 0 and 6")


@dataclass(frozen=True)
class ReviewDisplayContext:
    """Business context supplied by the application, never inferred from field names."""

    title: str
    purpose: str
    item_plural: str
    item_singular: str
    normal_explanation: str
    reviewer_action: str
    caveat: str
    group_explanation: str
    group_investigation: str
    features: Mapping[str, FeaturePresentation] = field(default_factory=dict)
    technical: TechnicalReviewContext | None = None
    review_intent: str = "anomaly_review"
    reference_kind: str = "historical"
    material_finding: str = ""
    group_labels: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self):
        if self.review_intent not in {"anomaly_review", "forecast_error_review", "regime_review", "rule_review"}:
            raise ValueError("review_intent must describe a completed review, not an unissued forecast")
        if self.reference_kind not in {"historical", "same_capture", "none"}:
            raise ValueError("reference_kind must be historical, same_capture, or none")


def _text(value: Any) -> str:
    return "Not available" if value is None else escape(str(value), quote=True)


def _count(value: int) -> str:
    return f"{value:,}"


def _pct(ratio: float) -> str:
    return f"{ratio:.1%}"


def _label(name: str, metadata: Mapping[str, Any], context: ReviewDisplayContext) -> str:
    feature = context.features.get(name)
    return feature.label if feature and feature.label else metadata.get(name, {}).get("label") or name.replace("_", " ")


def _display(name: str, value: Any, metadata: Mapping[str, Any], context: ReviewDisplayContext) -> str:
    if value is None:
        return "Not available"
    feature = context.features.get(name)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return _text(value)
    raw = float(value)
    if not math.isfinite(raw):
        return "Not available"
    divisor = feature.units_per_display_unit if feature else 1.0
    decimals = feature.decimals if feature else 2
    unit = feature.display_unit if feature and feature.display_unit else metadata.get(name, {}).get("unit", "")
    display = f"{raw / divisor:,.{decimals}f}".rstrip("0").rstrip(".") if decimals else f"{raw / divisor:,.0f}"
    return _text(f"{display} {unit}".strip())


def _group_name(group: str, order: Mapping[str, int], context: ReviewDisplayContext) -> str:
    return context.group_labels.get(group) or (
        f"Comparison group {order[group]}" if group in order else "Comparison group")


