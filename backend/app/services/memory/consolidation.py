"""Transactional consolidation for learned user memory."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.models.memory.long_term_memory import LongTermMemory
from backend.app.models.memory.user_preference import UserPreference
from backend.app.services.memory.retrieval import MEMORY_COLLECTION, memory_point_id

if TYPE_CHECKING:
    from backend.app.core.vector_db import VectorDB
    from backend.app.services.intelligence.embedding_service import EmbeddingService

logger = logging.getLogger(__name__)

STALE_AFTER_DAYS = 14
PRUNE_AFTER_DAYS = 30
PRUNE_CONFIDENCE_THRESHOLD = 0.15
LTM_DECAY_MULTIPLIER = 0.98
PREFERENCE_DECAY_MULTIPLIER = 0.995
DECAY_INTERVAL = timedelta(days=1)
MAX_CONSOLIDATION_ROWS = 500


@dataclass(frozen=True)
class ConsolidationReport:
    """Summary of one user's consolidation batch."""

    user_id: int
    duplicates_merged: int = 0
    preferences_resolved: int = 0
    memories_decayed: int = 0
    preferences_decayed: int = 0
    memories_pruned: int = 0
    preferences_pruned: int = 0
    corrections_applied: int = 0
    embeddings_repaired: int = 0

    @property
    def long_term_decayed(self) -> int:
        """Alias using the persistence model's name."""
        return self.memories_decayed

    @property
    def long_term_pruned(self) -> int:
        """Alias using the persistence model's name."""
        return self.memories_pruned

    @property
    def preference_conflicts_resolved(self) -> int:
        """Explicit alias for resolved preference conflicts."""
        return self.preferences_resolved

    @property
    def total_pruned(self) -> int:
        """Total rows hard-deleted in this batch."""
        return self.memories_pruned + self.preferences_pruned


def _normalize(text: str) -> str:
    """Normalize memory text for conservative duplicate matching."""
    normalized = unicodedata.normalize("NFKC", text).casefold()
    normalized = normalized.replace("_", " ")
    normalized = re.sub(r"[^\w\s]+", " ", normalized)
    return " ".join(normalized.split())


class MemoryConsolidator:
    """Consolidate one user's learned memory in a single transaction."""

    def __init__(
        self,
        db: Session,
        vector_db: VectorDB | None = None,
        embedding_service: EmbeddingService | None = None,
        repair_embeddings: bool = False,
    ) -> None:
        self._db = db
        self._vector_db = vector_db
        self._embedding_service = embedding_service
        self._repair_embeddings = repair_embeddings

    def consolidate_user(self, user_id: int) -> ConsolidationReport:
        """Merge, resolve, decay, and prune one user's learned memory."""
        try:
            merged, merged_vectors = self._merge_duplicate_memories(user_id)
            self._db.flush()
            corrections_applied, correction_vectors = self._apply_corrections(user_id)
            self._db.flush()
            preferences_resolved = self._resolve_preference_conflicts(user_id)
            self._db.flush()
            (
                memories_decayed,
                preferences_decayed,
                memories_pruned,
                preferences_pruned,
                pruned_vectors,
            ) = self._decay_and_prune(user_id)
            embeddings_repaired = self._repair_missing_embeddings(user_id) if self._repair_embeddings else 0
            self._db.flush()
            self._db.commit()
        except Exception:
            self._db.rollback()
            raise

        # Qdrant cleanup is best-effort and only runs after Postgres committed.
        self._delete_vector_points([*merged_vectors, *correction_vectors, *pruned_vectors])
        return ConsolidationReport(
            user_id=user_id,
            duplicates_merged=merged,
            preferences_resolved=preferences_resolved,
            memories_decayed=memories_decayed,
            preferences_decayed=preferences_decayed,
            memories_pruned=memories_pruned,
            preferences_pruned=preferences_pruned,
            corrections_applied=corrections_applied,
            embeddings_repaired=embeddings_repaired,
        )

    def decay_and_prune_user(self, user_id: int, *, commit: bool = True) -> ConsolidationReport:
        """Apply protocol decay and pruning without merge/conflict operations.

        ``commit=False`` lets a caller own the surrounding transaction: the
        batch is flushed but neither committed nor rolled back here.
        """
        try:
            (
                memories_decayed,
                preferences_decayed,
                memories_pruned,
                preferences_pruned,
                pruned_vectors,
            ) = self._decay_and_prune(user_id)
            if commit:
                self._db.commit()
                self._delete_vector_points(pruned_vectors)
            else:
                self._db.flush()
            return ConsolidationReport(
                user_id=user_id,
                memories_decayed=memories_decayed,
                preferences_decayed=preferences_decayed,
                memories_pruned=memories_pruned,
                preferences_pruned=preferences_pruned,
            )
        except Exception:
            if commit:
                self._db.rollback()
            raise

    def _decay_and_prune(self, user_id: int) -> tuple[int, int, int, int, list[str]]:
        memories_decayed = self._decay_stale_memories(user_id)
        preferences_decayed = self._decay_stale_preferences(user_id)
        memories_pruned, pruned_vectors = self._prune_inactive_memories(user_id)
        preferences_pruned = self._prune_inactive_preferences(user_id)
        return memories_decayed, preferences_decayed, memories_pruned, preferences_pruned, pruned_vectors

    def _apply_corrections(self, user_id: int) -> tuple[int, list[str]]:
        """Resolve correction winners and supersede matching fact rows only."""
        now = datetime.now(timezone.utc)

        # Load all active corrections, group by normalized title, pick winner per group
        corrections = (
            self._db.query(LongTermMemory)
            .filter(
                LongTermMemory.user_id == user_id,
                LongTermMemory.is_active.is_(True),
                func.lower(LongTermMemory.category) == "correction",
            )
            .order_by(
                LongTermMemory.confidence.desc(),
                LongTermMemory.created_at.desc(),
                LongTermMemory.id.asc(),
            )
            .all()
        )

        total_superseded = 0
        deactivated_vectors: list[str] = []
        winners: dict[str, LongTermMemory] = {}

        for correction in corrections:
            title_key = _normalize(correction.title)
            winner = winners.get(title_key)
            if winner is None:
                winners[title_key] = correction
                continue
            # Lower confidence (or older) correction becomes inactive
            correction.is_active = False
            correction.updated_at = now
            total_superseded += 1
            if correction.embedding_id:
                deactivated_vectors.append(correction.embedding_id)

        # Page through all active facts for this user, supersede those with corrections
        total_applied = 0
        last_id = 0
        while True:
            facts = (
                self._db.query(LongTermMemory)
                .filter(
                    LongTermMemory.user_id == user_id,
                    LongTermMemory.is_active.is_(True),
                    func.lower(LongTermMemory.category) == "fact",
                    LongTermMemory.id > last_id,
                )
                .order_by(LongTermMemory.id.asc())
                .limit(MAX_CONSOLIDATION_ROWS)
                .all()
            )
            if not facts:
                break
            last_id = facts[-1].id

            for fact in facts:
                if _normalize(fact.title) not in winners:
                    continue
                fact.is_active = False
                fact.updated_at = now
                total_applied += 1
                if fact.embedding_id:
                    deactivated_vectors.append(fact.embedding_id)

        return total_applied + total_superseded, deactivated_vectors

    def _merge_duplicate_memories(self, user_id: int) -> tuple[int, list[str]]:
        """Merge near-duplicate active memories using keyset paging."""
        total_merged = 0
        merged_vectors: list[str] = []

        # We need to process all active memories for this user.
        # Page by ascending id, carry winners across pages.
        # Precompute normalized keys once per memory.
        # Limit the winners list to prevent unbounded memory growth (P1-26).
        # We only need to compare against recent winners since duplicates
        # are typically close in ID space (similar memories created around
        # the same time). Keep at most MAX_WINNERS entries.
        MAX_WINNERS = 1000
        winners: list[tuple[LongTermMemory, tuple[str, str], str]] = []
        last_id = 0
        while True:
            memories = (
                self._db.query(LongTermMemory)
                .filter(
                    LongTermMemory.user_id == user_id,
                    LongTermMemory.is_active.is_(True),
                    LongTermMemory.id > last_id,
                )
                .order_by(LongTermMemory.id.asc())
                .limit(MAX_CONSOLIDATION_ROWS)
                .all()
            )
            if not memories:
                break
            last_id = memories[-1].id

            for memory in memories:
                key = self._memory_key(memory)
                text = " ".join(key)
                winner = next(
                    (
                        candidate
                        for candidate, candidate_key, candidate_text in winners
                        if candidate.category == memory.category
                        and self._is_duplicate(candidate_key, candidate_text, key, text)
                    ),
                    None,
                )
                if winner is None:
                    winners.append((memory, key, text))
                    # Prevent unbounded growth by evicting oldest winners
                    if len(winners) > MAX_WINNERS:
                        winners.pop(0)
                    continue
                self._merge_into(winner, memory)
                total_merged += 1
                if memory.embedding_id:
                    merged_vectors.append(memory.embedding_id)

        return total_merged, merged_vectors

    def _prune_inactive_memories(self, user_id: int) -> tuple[int, list[str]]:
        """Prune inactive low-confidence memories using keyset paging."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=PRUNE_AFTER_DAYS)
        total_pruned = 0
        pruned_vectors: list[str] = []
        last_id = 0
        while True:
            memories = (
                self._db.query(LongTermMemory)
                .filter(
                    LongTermMemory.user_id == user_id,
                    LongTermMemory.is_active.is_(False),
                    LongTermMemory.confidence < PRUNE_CONFIDENCE_THRESHOLD,
                    LongTermMemory.id > last_id,
                )
                .order_by(LongTermMemory.id.asc())
                .limit(MAX_CONSOLIDATION_ROWS)
                .all()
            )
            if not memories:
                break
            last_id = memories[-1].id

            for memory in memories:
                inactive_since = self._as_utc(memory.updated_at or memory.created_at)
                if inactive_since is None or inactive_since >= cutoff:
                    continue
                if memory.embedding_id:
                    pruned_vectors.append(memory.embedding_id)
                self._db.delete(memory)
                total_pruned += 1
        return total_pruned, pruned_vectors

    def _prune_inactive_preferences(self, user_id: int) -> int:
        """Prune inactive low-confidence preferences using keyset paging."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=PRUNE_AFTER_DAYS)
        total_pruned = 0
        last_id = 0
        while True:
            preferences = (
                self._db.query(UserPreference)
                .filter(
                    UserPreference.user_id == user_id,
                    UserPreference.is_active.is_(False),
                    UserPreference.confidence < PRUNE_CONFIDENCE_THRESHOLD,
                    UserPreference.id > last_id,
                )
                .order_by(UserPreference.id.asc())
                .limit(MAX_CONSOLIDATION_ROWS)
                .all()
            )
            if not preferences:
                break
            last_id = preferences[-1].id

            for preference in preferences:
                inactive_since = self._as_utc(preference.updated_at or preference.created_at)
                if inactive_since is None or inactive_since >= cutoff:
                    continue
                self._db.delete(preference)
                total_pruned += 1
        return total_pruned

    def _decay_stale_memories(self, user_id: int) -> int:
        """Decay stale active memories using keyset paging."""
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=STALE_AFTER_DAYS)
        decay_gate = now - DECAY_INTERVAL

        total_decayed = 0
        last_id = 0
        # Safety: limit pages to prevent infinite loops (P1-27)
        max_pages = 1000
        pages = 0
        while True:
            if pages >= max_pages:
                logger.warning(
                    "Decay stale memories reached max pages (%d) for user %d",
                    max_pages, user_id
                )
                break
            pages += 1

            memories = (
                self._db.query(LongTermMemory)
                .filter(
                    LongTermMemory.user_id == user_id,
                    LongTermMemory.is_active.is_(True),
                    LongTermMemory.id > last_id,
                )
                .order_by(LongTermMemory.id.asc())
                .limit(MAX_CONSOLIDATION_ROWS)
                .all()
            )
            if not memories:
                break
            last_id = memories[-1].id

            for memory in memories:
                effective_at = self._as_utc(memory.last_accessed_at or memory.created_at)
                if effective_at is None or effective_at >= cutoff:
                    continue
                last_decay = self._latest(memory.decayed_at, memory.updated_at)
                if last_decay is not None and last_decay > decay_gate:
                    continue
                memory.confidence = max(0.0, min(1.0, memory.confidence * LTM_DECAY_MULTIPLIER))
                memory.decayed_at = now
                total_decayed += 1
        return total_decayed

    def _decay_stale_preferences(self, user_id: int) -> int:
        """Decay stale active preferences using keyset paging."""
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=STALE_AFTER_DAYS)
        decay_gate = now - DECAY_INTERVAL

        total_decayed = 0
        last_id = 0
        # Safety: limit pages to prevent infinite loops (P1-27)
        max_pages = 1000
        pages = 0
        while True:
            if pages >= max_pages:
                logger.warning(
                    "Decay stale preferences reached max pages (%d) for user %d",
                    max_pages, user_id
                )
                break
            pages += 1

            preferences = (
                self._db.query(UserPreference)
                .filter(
                    UserPreference.user_id == user_id,
                    UserPreference.is_active.is_(True),
                    UserPreference.id > last_id,
                )
                .order_by(UserPreference.id.asc())
                .limit(MAX_CONSOLIDATION_ROWS)
                .all()
            )
            if not preferences:
                break
            last_id = preferences[-1].id

            for preference in preferences:
                effective_at = self._as_utc(preference.last_seen_at or preference.created_at)
                if effective_at is None or effective_at >= cutoff:
                    continue
                last_decay = self._as_utc(preference.updated_at)
                if last_decay is not None and last_decay > decay_gate:
                    continue
                preference.confidence = max(
                    0.0,
                    min(1.0, preference.confidence * PREFERENCE_DECAY_MULTIPLIER),
                )
                preference.updated_at = now
                total_decayed += 1
        return total_decayed

    def _resolve_preference_conflicts(self, user_id: int) -> int:
        """Resolve duplicate active preferences per (kind, key) group using SQL GROUP BY."""
        # Find (kind, key) groups with multiple active rows for this user
        groups = (
            self._db.query(UserPreference.kind, UserPreference.key)
            .filter(
                UserPreference.user_id == user_id,
                UserPreference.is_active.is_(True),
            )
            .group_by(UserPreference.kind, UserPreference.key)
            .having(func.count(UserPreference.id) > 1)
            .all()
        )

        total_resolved = 0
        now = datetime.now(timezone.utc)

        for kind, key in groups:
            prefs = (
                self._db.query(UserPreference)
                .filter(
                    UserPreference.user_id == user_id,
                    UserPreference.is_active.is_(True),
                    UserPreference.kind == kind,
                    UserPreference.key == key,
                )
                .order_by(
                    UserPreference.confidence.desc(),
                    UserPreference.last_seen_at.desc(),
                    UserPreference.id.asc(),
                )
                .all()
            )
            if len(prefs) < 2:
                continue
            for loser in prefs[1:]:
                loser.is_active = False
                loser.updated_at = now
                total_resolved += 1
        return total_resolved

    def _repair_missing_embeddings(self, user_id: int) -> int:
        """Backfill vectors for active rows that lost their embedding_id.

        Uses SELECT ... FOR UPDATE SKIP LOCKED to avoid race conditions where
        multiple consolidation processes repair the same memory (P2-111).
        """
        if self._vector_db is None or self._embedding_service is None:
            return 0

        # Use FOR UPDATE SKIP LOCKED to claim memories for repair without blocking
        # other consolidations. Each memory is claimed by one process only.
        memories = (
            self._db.query(LongTermMemory)
            .with_for_update(skip_locked=True)
            .filter(
                LongTermMemory.user_id == user_id,
                LongTermMemory.is_active.is_(True),
                LongTermMemory.embedding_id.is_(None),
            )
            .order_by(LongTermMemory.id.asc())
            .limit(MAX_CONSOLIDATION_ROWS)
            .all()
        )

        repaired = 0
        for memory in memories:
            try:
                vector = self._embedding_service.embed_strict(f"{memory.title}\n{memory.content}")
                point_id = memory_point_id(memory.id)
                payload = {
                    "user_id": memory.user_id,
                    "memory_id": memory.id,
                    "category": memory.category,
                    "confidence": memory.confidence,
                    "created_at": memory.created_at.isoformat() if memory.created_at else None,
                }
                succeeded = self._vector_db.upsert(
                    MEMORY_COLLECTION,
                    [{"id": point_id, "vector": vector, "payload": payload}],
                )
                if succeeded is not True:
                    logger.warning("Qdrant did not confirm embedding repair for memory %d", memory.id)
                    continue
                memory.embedding_id = str(point_id)
                repaired += 1
            except Exception as exc:
                logger.warning("Memory %d embedding repair failed: %s", memory.id, exc)
        return repaired

    def _delete_vector_points(self, point_ids: list[str]) -> None:
        """Best-effort Qdrant cleanup; never affects the committed DB batch."""
        if self._vector_db is None or not point_ids:
            return
        try:
            self._vector_db.delete(MEMORY_COLLECTION, point_ids)
        except Exception as exc:
            logger.warning("Memory consolidation vector cleanup failed: %s", exc)

    @staticmethod
    def _as_utc(value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @classmethod
    def _latest(cls, first: datetime | None, second: datetime | None) -> datetime | None:
        """Return the newest of two timestamps, normalizing to UTC."""
        first_utc = cls._as_utc(first)
        second_utc = cls._as_utc(second)
        if first_utc is None:
            return second_utc
        if second_utc is None:
            return first_utc
        return max(first_utc, second_utc)

    @staticmethod
    def _memory_key(memory: LongTermMemory) -> tuple[str, str]:
        return _normalize(memory.title), _normalize(memory.content)

    @staticmethod
    def _is_duplicate(
        winner_key: tuple[str, str],
        winner_text: str,
        candidate_key: tuple[str, str],
        candidate_text: str,
    ) -> bool:
        if winner_key == candidate_key:
            return True
        return SequenceMatcher(None, winner_text, candidate_text, autojunk=False).ratio() > 0.95

    @staticmethod
    def _merge_into(winner: LongTermMemory, loser: LongTermMemory) -> None:
        winner.access_count += loser.access_count
        winner_access = MemoryConsolidator._as_utc(winner.last_accessed_at)
        loser_access = MemoryConsolidator._as_utc(loser.last_accessed_at)
        if loser_access is not None and (winner_access is None or loser_access > winner_access):
            winner.last_accessed_at = loser_access
        winner.tags = list(dict.fromkeys([*(winner.tags or []), *(loser.tags or [])]))
        if not winner.source and loser.source:
            winner.source = loser.source
            winner.source_id = loser.source_id
        for source, source_id in ((winner.source, winner.source_id), (loser.source, loser.source_id)):
            if source:
                reference = f"source:{source}:{source_id}" if source_id is not None else f"source:{source}"
                if reference not in winner.tags:
                    winner.tags.append(reference)
        loser.is_active = False
        loser.updated_at = datetime.now(timezone.utc)
