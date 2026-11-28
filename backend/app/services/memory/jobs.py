"""Periodic memory consolidation and backfill jobs."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Callable

from sqlalchemy.orm import Session

from backend.app.core.logging import copy_request_id_context, restore_request_id_context
from backend.app.core.vector_db import get_vector_db
from backend.app.db.session import SessionLocal
from backend.app.models.memory.long_term_memory import LongTermMemory
from backend.app.models.memory.user_preference import UserPreference
from backend.app.services.intelligence.embedding_service import get_embedding_service
from backend.app.services.memory.consolidation import MemoryConsolidator

logger = logging.getLogger(__name__)

_CONSOLIDATION_INTERVAL_SECONDS = 600
_CONSOLIDATION_BATCH_SIZE = 50
_consolidation_task: asyncio.Task[None] | None = None


def background_jobs_enabled() -> bool:
    """Return True when background jobs should run (not under pytest)."""
    return "pytest" not in sys.modules


async def run_memory_consolidation(
    session_factory: Callable[[], Session] | None = None,
    *,
    user_id: int | None = None,
    limit: int = _CONSOLIDATION_BATCH_SIZE,
    repair_embeddings: bool = False,
) -> list[tuple[int, int]]:
    """Run one bounded consolidation batch in a fresh database session.

    Returns list of (user_id, memories_decayed) tuples for users processed.
    """
    factory = session_factory or SessionLocal
    db = factory()
    try:
        vector_db = get_vector_db() if repair_embeddings else None
        embedding_service = get_embedding_service() if repair_embeddings else None
        consolidator = MemoryConsolidator(
            db,
            vector_db=vector_db,
            embedding_service=embedding_service,
            repair_embeddings=repair_embeddings,
        )

        # Get users who have memories or preferences
        if user_id is not None:
            user_ids = [user_id]
        else:
            # Only users with active long-term memories or preferences
            memory_user_ids = {
                uid
                for (uid,) in db.query(LongTermMemory.user_id)
                .filter(LongTermMemory.is_active.is_(True))
                .distinct()
                .all()
            }
            pref_user_ids = {
                uid
                for (uid,) in db.query(UserPreference.user_id)
                .filter(UserPreference.is_active.is_(True))
                .distinct()
                .all()
            }
            user_ids = list(memory_user_ids | pref_user_ids)[:limit]

        results = []
        for uid in user_ids:
            try:
                report = consolidator.consolidate_user(uid)
                results.append((uid, report.memories_decayed))
                logger.info(
                    "Consolidation for user %d: merged=%d resolved=%d decayed=%d pruned=%d",
                    uid,
                    report.duplicates_merged,
                    report.preferences_resolved,
                    report.memories_decayed + report.preferences_decayed,
                    report.total_pruned,
                )
            except Exception as exc:
                logger.warning("Consolidation failed for user %d: %s", uid, exc)

        return results
    finally:
        db.close()


async def _periodic_memory_consolidation() -> None:
    """Background task: run memory consolidation periodically."""
    while True:
        try:
            await asyncio.sleep(_CONSOLIDATION_INTERVAL_SECONDS)
            if not background_jobs_enabled():
                continue
            await run_memory_consolidation()
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Periodic memory consolidation failed: %s", exc)


def start_memory_consolidation_job() -> None:
    """Start the periodic consolidation background task."""
    global _consolidation_task
    if _consolidation_task is None or _consolidation_task.done():
        ctx = copy_request_id_context()
        async def _wrapped() -> None:
            restore_request_id_context(ctx)
            await _periodic_memory_consolidation()
        _consolidation_task = asyncio.create_task(_wrapped())
        logger.info(
            "Memory consolidation job started (%ss interval)",
            _CONSOLIDATION_INTERVAL_SECONDS,
        )


async def cancel_memory_consolidation_tasks() -> None:
    """Cancel the periodic consolidation background task."""
    global _consolidation_task
    if _consolidation_task is not None and not _consolidation_task.done():
        _consolidation_task.cancel()
        try:
            await _consolidation_task
        except asyncio.CancelledError:
            pass
        _consolidation_task = None
        logger.info("Memory consolidation job cancelled")
