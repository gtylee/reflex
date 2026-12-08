"""Typed, explicitly approved normalized case-intake contract."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from typing import Any

from pydantic import Field, model_validator

from reflex.core.models.base import FrozenModel
from reflex.event_listener import _json, _valid_name


class CaseIntakeConfig(FrozenModel):
    """Explicit normalized source, event grain, closure and resource bounds."""

    intake_id: str
    source_topic: str
    completed_topic: str
    late_topic: str
    source_identity: str = Field(min_length=1, max_length=200)
    activity_event_type: str = Field(min_length=1, max_length=200)
    closure_event_type: str = Field(min_length=1, max_length=200)
    case_id_attribute: str = Field(min_length=1, max_length=120)
    activity_attribute: str = Field(min_length=1, max_length=120)
    completed_event_type: str = Field(min_length=1, max_length=200)
    late_event_type: str = Field(min_length=1, max_length=200)
    max_open_cases: int = Field(default=1000, ge=1, le=10_000, strict=True)
    max_events_per_case: int = Field(default=100, ge=1, le=1000, strict=True)
    max_case_duration_seconds: int = Field(default=30 * 86400, ge=1, le=366 * 86400, strict=True)
    max_input_payload_bytes: int = Field(default=65_536, ge=512, le=1_048_576, strict=True)

    @model_validator(mode="after")
    def validate_routing(self):
        for name in ("intake_id", "source_topic", "completed_topic", "late_topic"):
            _valid_name(getattr(self, name), name)
        for name in ("source_identity", "activity_event_type", "closure_event_type",
                     "completed_event_type", "late_event_type", "case_id_attribute", "activity_attribute"):
            _source_text(getattr(self, name), name)
        if len({self.source_topic, self.completed_topic, self.late_topic}) != 3:
            raise ValueError("source, completed and late topics must be distinct")
        if len({self.activity_event_type, self.closure_event_type,
                self.completed_event_type, self.late_event_type}) != 4:
            raise ValueError("activity, closure, completed and late event types must be distinct")
        if self.case_id_attribute == self.activity_attribute:
            raise ValueError("case and activity fields must be distinct")
        return self

    @property
    def digest(self) -> str:
        return sha256(_json(self).encode()).hexdigest()


class CaseIntakePausedError(ValueError):
    """Source or resource contract violation; do not advance the cursor."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _source_text(value: Any, label: str, maximum: int = 200) -> str:
    if (not isinstance(value, str) or not value.strip() or value != value.strip()
            or len(value) > maximum or any(ord(ch) < 32 for ch in value)):
        raise CaseIntakePausedError(f"normalized {label} must be non-empty bounded text")
    return value
