"""Shared business-display metadata and unit formatting for review reports."""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
import math
from typing import Any, Mapping

from .review_technical import TechnicalReviewContext
from .review_visuals import BarChart, DotComparison, FlowChart, PartitionChart, TimeChart


@dataclass(frozen=True)
class FeaturePresentation:
    """Domain-owned terminology and optional display-only unit conversion."""

    title: str
    investigation: str
    label: str = ""
    display_unit: str = ""
    units_per_display_unit: float = 1.0
    decimals: int = 1
    # Score-only/latent dimensions are not domain observations. A driver can
    # explicitly point to a separately recorded domain measure for display.
    comparison_kind: str = "native"
    comparison_feature: str | None = None

    def __post_init__(self):
        if not math.isfinite(self.units_per_display_unit) or self.units_per_display_unit <= 0:
            raise ValueError("display conversion must be positive and finite")
        if not 0 <= self.decimals <= 6:
            raise ValueError("display decimals must be between 0 and 6")
        if self.comparison_kind not in {"native", "score_only", "none"}:
            raise ValueError("comparison_kind must be native, score_only, or none")


@dataclass(frozen=True)
class ReviewSummary:
    """Application-authored 30-second answer; numbers must be from the saved evidence."""

    purpose: str
    finding: str
    normal: str
    action: str
    limit: str
    example: str = ""

    @property
    def word_count(self) -> int:
        return len(" ".join((self.purpose, self.finding, self.normal, self.example,
                             self.action, self.limit)).split())

    def __post_init__(self):
        for value in (self.purpose, self.finding, self.normal, self.action, self.limit):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("quick summary must answer purpose, finding, normal, action and limitation")
        if not isinstance(self.example, str) or self.word_count > 100:
            raise ValueError("quick summary must use at most 100 business words")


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
    quick_summary: ReviewSummary | None = None
    charts: tuple[BarChart | DotComparison | FlowChart | PartitionChart | TimeChart, ...] = ()

    def __post_init__(self):
        if self.review_intent not in {"anomaly_review", "forecast_error_review", "regime_review", "rule_review"}:
            raise ValueError("review_intent must describe a completed review, not an unissued forecast")
        if self.reference_kind not in {"historical", "same_capture", "none"}:
            raise ValueError("reference_kind must be historical, same_capture, or none")
        if self.quick_summary is not None and (
            not isinstance(self.quick_summary, ReviewSummary)
            or self.quick_summary.word_count + len(self.title.split()) > 100
        ):
            raise ValueError("quick summary and business question must fit within 100 words")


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




def _comparison_feature(name: str, context: ReviewDisplayContext) -> str | None:
    """Resolve an explicitly declared domain measure instead of a score-only dimension."""
    source = context.features.get(name)
    target_name = source.comparison_feature if source and source.comparison_feature else name
    target = context.features.get(target_name)
    if target and target.comparison_kind != "native":
        return None
    if source and source.comparison_feature is not None:
        # Mapping to an unknown feature is not domain evidence. The caller
        # must supply its display contract explicitly.
        return target_name if target is not None else None
    if source and source.comparison_kind != "native":
        return None
    return target_name
