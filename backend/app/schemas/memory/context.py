"""Pydantic schemas for Memory Context Protocol API endpoints."""

from __future__ import annotations

from pydantic import BaseModel, Field


class UserPreferenceResponse(BaseModel):
    """Response model for a user preference."""

    id: int
    kind: str
    key: str
    value: str
    confidence: float = Field(ge=0.0, le=1.0)
    source: str
    source_id: int | None = None
    last_seen_at: str
    is_active: bool
    created_at: str
    updated_at: str


class UserPreferenceCreate(BaseModel):
    """Request model for creating/updating a user preference."""

    kind: str = Field(pattern="^(style|expertise|project|topic|constraint)$")
    key: str = Field(min_length=1, max_length=128)
    value: str = Field(min_length=1)


class UserPreferenceUpdate(BaseModel):
    """Request model for updating a user preference."""

    value: str | None = Field(default=None, min_length=1)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    is_active: bool | None = None


class ContextBlockResponse(BaseModel):
    """Response model for a context block in the preview."""

    provider: str
    title: str
    text: str
    tokens: int
    priority: int
    items: list[dict] = []


class ContextPreviewResponse(BaseModel):
    """Response model for the context preview endpoint."""

    system_prompt: str
    blocks: list[ContextBlockResponse]
    total_tokens: int
    fixed_tokens: int
    budget_tokens: int
    remaining_tokens: int
    budget: dict[str, int]
    dropped: list[str]
    adaptation_instruction: str
