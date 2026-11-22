"""Memory Context Protocol API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.app.core.db import get_current_user, get_db
from backend.app.db.session import SessionLocal
from backend.app.models.interaction.user import User
from backend.app.models.memory.user_preference import UserPreference
from backend.app.schemas.memory.context import (
    ContextBlockResponse,
    ContextPreviewResponse,
    UserPreferenceCreate,
    UserPreferenceResponse,
    UserPreferenceUpdate,
)
from backend.app.services.memory.assembly import ContextAssemblyService
from backend.app.services.memory.protocol import ContextRequest
from backend.app.services.memory.providers import build_default_providers

router = APIRouter(prefix="/context", tags=["memory-context"])


@router.get("/preview", response_model=ContextPreviewResponse)
async def preview_context(
    query: str = Query(..., min_length=1, max_length=1000, description="Query to build context for"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Preview the assembled context for a given query.

    This endpoint builds the full Memory Context Protocol prompt without
    actually sending it to an LLM. Useful for debugging and understanding
    what context would be injected.
    """
    try:
        assembler = ContextAssemblyService(build_default_providers("chat"))
        resolved_model = "qwen3:8b"  # default
        model_context_window = 8192

        # Try to resolve actual model info
        try:
            from backend.app.services.intelligence.llm.manager import llm_manager

            resolved = await llm_manager.resolve_model_id(None)
            if resolved:
                resolved_model = resolved
                model_context_window = await llm_manager.resolve_context_window(resolved_model, db=db)
        except Exception:
            pass  # Use defaults

        context_request = ContextRequest(
            session_factory=SessionLocal,
            user_id=current_user.id,
            user_message=query,
            conversation_id=None,
            model_context_window=model_context_window,
            reserved_output_tokens=max(2048, int(model_context_window * 0.10)),
            tool_overhead_tokens=0,
            base_prompt="",
            operational_prompt="",
            purpose="chat",
        )
        assembled = await assembler.build(context_request)

        return ContextPreviewResponse(
            system_prompt=assembled.system_prompt,
            blocks=[
                ContextBlockResponse(
                    provider=block.provider,
                    title=block.title,
                    text=block.text,
                    tokens=block.tokens,
                    priority=block.priority,
                    items=block.items,
                )
                for block in assembled.blocks
            ],
            total_tokens=assembled.total_tokens,
            fixed_tokens=assembled.fixed_tokens,
            budget_tokens=assembled.budget_tokens,
            remaining_tokens=assembled.remaining_tokens,
            budget=assembled.budget,
            dropped=assembled.dropped,
            adaptation_instruction=assembled.adaptation_instruction,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Context preview failed: {exc}")


@router.get("/preferences", response_model=list[UserPreferenceResponse])
async def list_preferences(
    kind: str | None = Query(None, description="Filter by preference kind"),
    active_only: bool = Query(True, description="Only return active preferences"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List all learned preferences for the current user."""
    query = db.query(UserPreference).filter(UserPreference.user_id == current_user.id)

    if kind:
        query = query.filter(UserPreference.kind == kind)

    if active_only:
        query = query.filter(UserPreference.is_active.is_(True))

    preferences = query.order_by(
        UserPreference.confidence.desc(),
        UserPreference.last_seen_at.desc(),
        UserPreference.id.asc(),
    ).all()

    return [
        UserPreferenceResponse(
            id=p.id,
            kind=p.kind,
            key=p.key,
            value=p.value,
            confidence=p.confidence,
            source=p.source,
            source_id=p.source_id,
            last_seen_at=p.last_seen_at.isoformat() if p.last_seen_at else "",
            is_active=p.is_active,
            created_at=p.created_at.isoformat() if p.created_at else "",
            updated_at=p.updated_at.isoformat() if p.updated_at else "",
        )
        for p in preferences
    ]


@router.put("/preferences", response_model=UserPreferenceResponse, status_code=201)
async def upsert_preference(
    payload: UserPreferenceCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Create or update a user preference explicitly.

    Explicit preferences use source="explicit" and confidence=1.0,
    overriding any learned preferences with the same (kind, key).
    """
    # Check for existing active preference with same kind+key
    existing = (
        db.query(UserPreference)
        .filter(
            UserPreference.user_id == current_user.id,
            UserPreference.kind == payload.kind,
            UserPreference.key == payload.key,
            UserPreference.is_active.is_(True),
        )
        .first()
    )

    if existing:
        # Update existing
        existing.value = payload.value
        existing.confidence = 1.0
        existing.source = "explicit"
        existing.source_id = None
        existing.is_active = True
        db.commit()
        db.refresh(existing)
        return UserPreferenceResponse(
            id=existing.id,
            kind=existing.kind,
            key=existing.key,
            value=existing.value,
            confidence=existing.confidence,
            source=existing.source,
            source_id=existing.source_id,
            last_seen_at=existing.last_seen_at.isoformat() if existing.last_seen_at else "",
            is_active=existing.is_active,
            created_at=existing.created_at.isoformat() if existing.created_at else "",
            updated_at=existing.updated_at.isoformat() if existing.updated_at else "",
        )

    # Create new
    preference = UserPreference(
        user_id=current_user.id,
        kind=payload.kind,
        key=payload.key,
        value=payload.value,
        confidence=1.0,
        source="explicit",
        source_id=None,
        is_active=True,
    )
    db.add(preference)
    db.commit()
    db.refresh(preference)

    return UserPreferenceResponse(
        id=preference.id,
        kind=preference.kind,
        key=preference.key,
        value=preference.value,
        confidence=preference.confidence,
        source=preference.source,
        source_id=preference.source_id,
        last_seen_at=preference.last_seen_at.isoformat() if preference.last_seen_at else "",
        is_active=preference.is_active,
        created_at=preference.created_at.isoformat() if preference.created_at else "",
        updated_at=preference.updated_at.isoformat() if preference.updated_at else "",
    )


@router.patch("/preferences/{preference_id}", response_model=UserPreferenceResponse)
async def update_preference(
    preference_id: int,
    payload: UserPreferenceUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update a user preference."""
    preference = (
        db.query(UserPreference)
        .filter(
            UserPreference.id == preference_id,
            UserPreference.user_id == current_user.id,
        )
        .first()
    )

    if not preference:
        raise HTTPException(status_code=404, detail="Preference not found")

    if payload.value is not None:
        preference.value = payload.value
    if payload.confidence is not None:
        preference.confidence = payload.confidence
    if payload.is_active is not None:
        preference.is_active = payload.is_active

    db.commit()
    db.refresh(preference)

    return UserPreferenceResponse(
        id=preference.id,
        kind=preference.kind,
        key=preference.key,
        value=preference.value,
        confidence=preference.confidence,
        source=preference.source,
        source_id=preference.source_id,
        last_seen_at=preference.last_seen_at.isoformat() if preference.last_seen_at else "",
        is_active=preference.is_active,
        created_at=preference.created_at.isoformat() if preference.created_at else "",
        updated_at=preference.updated_at.isoformat() if preference.updated_at else "",
    )


@router.delete("/preferences/{preference_id}", response_model=dict)
async def delete_preference(
    preference_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Deactivate (soft delete) a user preference."""
    preference = (
        db.query(UserPreference)
        .filter(
            UserPreference.id == preference_id,
            UserPreference.user_id == current_user.id,
        )
        .first()
    )

    if not preference:
        raise HTTPException(status_code=404, detail="Preference not found")

    preference.is_active = False
    db.commit()

    return {"status": "deactivated", "id": preference_id}
