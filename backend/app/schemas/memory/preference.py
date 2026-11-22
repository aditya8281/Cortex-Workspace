"""Pydantic schemas for user preference storage."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

PreferenceKind = Literal["style", "expertise", "project", "topic", "constraint"]
PreferenceSource = Literal["conversation", "explicit", "profile"]


class PreferenceUpsert(BaseModel):
    """Validated payload for creating or updating one user preference."""

    kind: PreferenceKind
    key: str = Field(..., min_length=1, max_length=128)
    value: str = Field(..., min_length=1)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    source: PreferenceSource = Field(default="conversation")
    source_id: int | None = Field(default=None, ge=1)

    @field_validator("key")
    @classmethod
    def normalize_key(cls, value: str) -> str:
        """Store keys as normalized lowercase slugs."""
        normalized = re.sub(r"[^a-z0-9]+", "_", value.strip().casefold()).strip("_")
        if not normalized:
            raise ValueError("Preference key must contain at least one alphanumeric character")
        return normalized

    @field_validator("value", "source")
    @classmethod
    def strip_text(cls, value: str) -> str:
        """Trim surrounding whitespace without changing canonical value case."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("Value must not be empty")
        return stripped
