"""Behavior tests for user-scoped memory consolidation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.app.db.base import Base
from backend.app.models.memory.long_term_memory import LongTermMemory
from backend.app.models.memory.user_preference import UserPreference
from backend.app.services.memory.consolidation import (
    MAX_CONSOLIDATION_ROWS,
    PREFERENCE_DECAY_MULTIPLIER,
    MemoryConsolidator,
)
from backend.app.services.memory.decay import ForgettingService
from backend.app.services.memory.long_term import LongTermMemoryService
from backend.app.services.memory.retrieval import MEMORY_COLLECTION, memory_point_id


@pytest.fixture()
def committed_db_session():
    """Session with real commits for transaction rollback verification."""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


class FakeVectorDB:
    """Minimal VectorDB stand-in that records cleanup and repair calls."""

    def __init__(self) -> None:
        self.deleted: list[tuple[str, list[str]]] = []
        self.upserts: list[tuple[str, list[dict]]] = []
        self.delete_failure: Exception | None = None
        self.delete_in_transaction: bool | None = None
        self._session = None

    def watch_session(self, session) -> None:
        self._session = session

    def delete(self, collection: str, point_ids: list[str]) -> None:
        if self._session is not None:
            self.delete_in_transaction = self._session.in_transaction()
        if self.delete_failure is not None:
            raise self.delete_failure
        self.deleted.append((collection, list(point_ids)))

    def upsert(self, collection: str, points: list[dict]) -> bool:
        self.upserts.append((collection, points))
        return True


class FakeEmbeddingService:
    """Deterministic strict embedding stand-in with optional failures."""

    def __init__(self, fail_marker: str | None = None) -> None:
        self.fail_marker = fail_marker
        self.calls: list[str] = []

    def embed_strict(self, text: str) -> list[float]:
        self.calls.append(text)
        if self.fail_marker and self.fail_marker in text:
            raise RuntimeError("injected embedding failure")
        return [0.1, 0.2, 0.3]


def _stale_memory(**overrides) -> LongTermMemory:
    now = datetime.now(timezone.utc)
    values = {
        "user_id": 1,
        "category": "fact",
        "title": "Old fact",
        "content": "Old fact content",
        "confidence": 0.8,
        "access_count": 0,
        "tags": [],
        "last_accessed_at": now - timedelta(days=20),
        "created_at": now - timedelta(days=30),
        "updated_at": now - timedelta(days=20),
        "is_active": True,
    }
    values.update(overrides)
    return LongTermMemory(**values)


def _stale_preference(**overrides) -> UserPreference:
    now = datetime.now(timezone.utc)
    values = {
        "user_id": 1,
        "kind": "style",
        "key": "explanation_depth",
        "value": "concise",
        "confidence": 0.8,
        "last_seen_at": now - timedelta(days=20),
        "created_at": now - timedelta(days=30),
        "updated_at": now - timedelta(days=20),
        "is_active": True,
    }
    values.update(overrides)
    return UserPreference(**values)


def test_duplicate_long_term_memories_merge_into_highest_confidence_row(db_session):
    winner = LongTermMemory(
        user_id=1,
        category="fact",
        title="Deployment target",
        content="Production runs on Kubernetes",
        confidence=0.9,
        access_count=2,
        source="conversation",
        source_id=10,
        tags=["production"],
        is_active=True,
    )
    duplicate = LongTermMemory(
        user_id=1,
        category="fact",
        title=" deployment   target! ",
        content="Production runs on Kubernetes.",
        confidence=0.6,
        access_count=3,
        source="manual",
        source_id=20,
        tags=["infra"],
        is_active=True,
    )
    db_session.add_all([winner, duplicate])
    db_session.commit()

    report = MemoryConsolidator(db_session).consolidate_user(1)

    db_session.refresh(winner)
    db_session.refresh(duplicate)
    assert report.duplicates_merged == 1
    assert winner.is_active is True
    assert winner.confidence == 0.9
    assert winner.access_count == 5
    assert {"production", "infra"}.issubset(set(winner.tags))
    assert duplicate.is_active is False


def test_near_duplicate_long_term_memories_merge_but_unrelated_facts_do_not(db_session):
    winner = LongTermMemory(
        user_id=1,
        category="fact",
        title="Deployment target",
        content="Production runs on Kubernetes clusters",
        confidence=0.9,
        access_count=0,
        tags=[],
        is_active=True,
    )
    near_duplicate = LongTermMemory(
        user_id=1,
        category="fact",
        title="Deployment target",
        content="Production runs on Kubernetes cluster",
        confidence=0.7,
        access_count=0,
        tags=[],
        is_active=True,
    )
    unrelated = LongTermMemory(
        user_id=1,
        category="fact",
        title="Database target",
        content="Production runs on PostgreSQL",
        confidence=0.8,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add_all([winner, near_duplicate, unrelated])
    db_session.commit()

    report = MemoryConsolidator(db_session).consolidate_user(1)

    db_session.refresh(near_duplicate)
    db_session.refresh(unrelated)
    assert report.duplicates_merged == 1
    assert near_duplicate.is_active is False
    assert unrelated.is_active is True


def test_conflicting_preferences_keep_higher_confidence_and_retain_inactive_audit_row(db_session):
    # Simulate a legacy/partially migrated database containing two active rows.
    db_session.execute(text("DROP INDEX IF EXISTS uq_user_preferences_active"))
    try:
        winner = UserPreference(
            user_id=1,
            kind="style",
            key="explanation_depth",
            value="concise",
            confidence=0.9,
            source="conversation",
            source_id=11,
            is_active=True,
        )
        loser = UserPreference(
            user_id=1,
            kind="style",
            key="explanation_depth",
            value="in_depth",
            confidence=0.6,
            source="conversation",
            source_id=12,
            is_active=True,
        )
        db_session.add_all([winner, loser])
        db_session.commit()

        report = MemoryConsolidator(db_session).consolidate_user(1)

        db_session.refresh(winner)
        db_session.refresh(loser)
        assert report.preferences_resolved == 1
        assert winner.is_active is True
        assert loser.is_active is False
        assert db_session.get(UserPreference, loser.id) is not None
    finally:
        db_session.execute(
            text(
                "CREATE UNIQUE INDEX uq_user_preferences_active "
                "ON user_preferences (user_id, kind, key) WHERE is_active = 1"
            )
        )
        db_session.commit()


def test_stale_long_term_memory_decays_by_exact_multiplier(db_session):
    stale = _stale_memory()
    recent = _stale_memory(
        title="Recent fact",
        content="Recent fact content",
        last_accessed_at=datetime.now(timezone.utc) - timedelta(days=2),
        updated_at=datetime.now(timezone.utc) - timedelta(days=2),
    )
    db_session.add_all([stale, recent])
    db_session.commit()

    report = MemoryConsolidator(db_session).consolidate_user(1)

    db_session.refresh(stale)
    db_session.refresh(recent)
    assert report.memories_decayed == 1
    assert stale.confidence == pytest.approx(0.8 * 0.98)
    assert stale.decayed_at is not None
    assert recent.confidence == 0.8


def test_unused_preference_decays_more_slowly_than_long_term_memory(db_session):
    stale = _stale_preference()
    recent = _stale_preference(
        key="response_format",
        value="bullets",
        last_seen_at=datetime.now(timezone.utc) - timedelta(days=2),
        updated_at=datetime.now(timezone.utc) - timedelta(days=2),
    )
    db_session.add_all([stale, recent])
    db_session.commit()

    report = MemoryConsolidator(db_session).consolidate_user(1)

    db_session.refresh(stale)
    db_session.refresh(recent)
    assert report.preferences_decayed == 1
    assert stale.confidence == pytest.approx(0.8 * PREFERENCE_DECAY_MULTIPLIER)
    assert recent.confidence == 0.8


def test_decay_runs_at_most_once_per_day_for_memory_and_preference(db_session):
    memory = _stale_memory()
    preference = _stale_preference()
    db_session.add_all([memory, preference])
    db_session.commit()

    first = MemoryConsolidator(db_session).consolidate_user(1)
    second = MemoryConsolidator(db_session).consolidate_user(1)

    db_session.refresh(memory)
    db_session.refresh(preference)
    assert first.memories_decayed == 1
    assert first.preferences_decayed == 1
    assert second.memories_decayed == 0
    assert second.preferences_decayed == 0
    assert memory.confidence == pytest.approx(0.8 * 0.98)
    assert preference.confidence == pytest.approx(0.8 * PREFERENCE_DECAY_MULTIPLIER)


def test_decay_boundary_at_fourteen_days_and_prune_boundary_at_thirty_days(db_session):
    now = datetime.now(timezone.utc)
    inside_stale_window = _stale_memory(
        title="Inside stale window",
        last_accessed_at=now - timedelta(days=14) + timedelta(seconds=5),
        updated_at=now - timedelta(days=14) + timedelta(seconds=5),
    )
    outside_stale_window = _stale_memory(
        title="Outside stale window",
        last_accessed_at=now - timedelta(days=14) - timedelta(seconds=5),
        updated_at=now - timedelta(days=14) - timedelta(seconds=5),
    )
    inside_prune_window = _stale_memory(
        title="Inside prune window",
        is_active=False,
        confidence=0.1,
        last_accessed_at=None,
        updated_at=now - timedelta(days=30) + timedelta(seconds=5),
    )
    outside_prune_window = _stale_memory(
        title="Outside prune window",
        is_active=False,
        confidence=0.1,
        last_accessed_at=None,
        updated_at=now - timedelta(days=30) - timedelta(seconds=5),
    )
    db_session.add_all([inside_stale_window, outside_stale_window, inside_prune_window, outside_prune_window])
    db_session.commit()

    report = MemoryConsolidator(db_session).consolidate_user(1)

    db_session.refresh(inside_stale_window)
    db_session.refresh(outside_stale_window)
    assert inside_stale_window.confidence == 0.8
    assert outside_stale_window.confidence == pytest.approx(0.8 * 0.98)
    assert report.memories_decayed == 1
    assert report.memories_pruned == 1
    assert db_session.get(LongTermMemory, inside_prune_window.id) is not None
    assert db_session.get(LongTermMemory, outside_prune_window.id) is None


def test_prune_confidence_boundary_uses_strictly_below_point_one_five(db_session):
    now = datetime.now(timezone.utc)
    at_threshold = _stale_memory(
        title="At threshold",
        is_active=False,
        confidence=0.15,
        last_accessed_at=None,
        updated_at=now - timedelta(days=40),
    )
    below_threshold = _stale_memory(
        title="Below threshold",
        is_active=False,
        confidence=0.149,
        last_accessed_at=None,
        updated_at=now - timedelta(days=40),
    )
    db_session.add_all([at_threshold, below_threshold])
    db_session.commit()

    report = MemoryConsolidator(db_session).consolidate_user(1)

    assert report.memories_pruned == 1
    assert db_session.get(LongTermMemory, at_threshold.id) is not None
    assert db_session.get(LongTermMemory, below_threshold.id) is None


def test_inactive_low_confidence_rows_are_pruned_only_after_thirty_days(db_session):
    now = datetime.now(timezone.utc)
    old_memory = LongTermMemory(
        user_id=1,
        category="fact",
        title="Old inactive memory",
        content="Old inactive memory content",
        confidence=0.1,
        access_count=0,
        tags=[],
        is_active=False,
        created_at=now - timedelta(days=40),
        updated_at=now - timedelta(days=31),
    )
    recent_memory = LongTermMemory(
        user_id=1,
        category="fact",
        title="Recent inactive memory",
        content="Recent inactive memory content",
        confidence=0.1,
        access_count=0,
        tags=[],
        is_active=False,
        created_at=now - timedelta(days=40),
        updated_at=now - timedelta(days=29),
    )
    old_preference = UserPreference(
        user_id=1,
        kind="topic",
        key="obsolete",
        value="old",
        confidence=0.1,
        is_active=False,
        created_at=now - timedelta(days=40),
        updated_at=now - timedelta(days=31),
    )
    recent_preference = UserPreference(
        user_id=1,
        kind="topic",
        key="recent",
        value="current",
        confidence=0.1,
        is_active=False,
        created_at=now - timedelta(days=40),
        updated_at=now - timedelta(days=29),
    )
    db_session.add_all([old_memory, recent_memory, old_preference, recent_preference])
    db_session.commit()
    old_memory_id = old_memory.id
    old_preference_id = old_preference.id

    report = MemoryConsolidator(db_session).consolidate_user(1)

    assert report.memories_pruned == 1
    assert report.preferences_pruned == 1
    assert db_session.get(LongTermMemory, old_memory_id) is None
    assert db_session.get(UserPreference, old_preference_id) is None
    assert recent_memory.is_active is False
    assert recent_preference.is_active is False


def test_consolidation_never_changes_another_users_rows(db_session):
    now = datetime.now(timezone.utc)
    # Use schema-valid user-2 data: distinct (kind, key) pairs
    other_memory = _stale_memory(user_id=2, title="Other user memory", content="Other user memory content")
    other_duplicate = _stale_memory(user_id=2, title="Other user memory", content="Other user memory content")
    other_preference = _stale_preference(user_id=2, key="explanation_depth")
    other_conflict = _stale_preference(user_id=2, key="response_format", value="bullets", confidence=0.7)
    other_inactive = _stale_memory(
        user_id=2,
        title="Other inactive",
        is_active=False,
        confidence=0.1,
        last_accessed_at=None,
        updated_at=now - timedelta(days=40),
    )
    db_session.add_all([other_memory, other_duplicate, other_preference, other_conflict, other_inactive])
    db_session.commit()

    report = MemoryConsolidator(db_session).consolidate_user(1)

    db_session.refresh(other_memory)
    db_session.refresh(other_duplicate)
    db_session.refresh(other_preference)
    db_session.refresh(other_conflict)
    assert report.user_id == 1
    assert report.duplicates_merged == 0
    assert report.preferences_resolved == 0
    assert report.memories_pruned == 0
    assert other_memory.confidence == 0.8
    assert other_memory.is_active is True
    assert other_duplicate.is_active is True
    assert other_preference.confidence == 0.8
    assert other_preference.is_active is True
    assert other_conflict.is_active is True
    assert db_session.get(LongTermMemory, other_inactive.id) is not None


def test_mid_run_failure_rolls_back_all_changes_for_the_user(committed_db_session):
    winner = LongTermMemory(
        user_id=1,
        category="fact",
        title="Deployment target",
        content="Production runs on Kubernetes",
        confidence=0.9,
        access_count=2,
        tags=[],
        is_active=True,
    )
    duplicate = LongTermMemory(
        user_id=1,
        category="fact",
        title="deployment target",
        content="Production runs on Kubernetes",
        confidence=0.6,
        access_count=3,
        tags=[],
        is_active=True,
    )
    committed_db_session.add_all([winner, duplicate])
    committed_db_session.commit()

    class FailingConsolidator(MemoryConsolidator):
        def _decay_stale_memories(self, user_id: int) -> int:
            raise RuntimeError("injected consolidation failure")

    with pytest.raises(RuntimeError, match="injected consolidation failure"):
        FailingConsolidator(committed_db_session).consolidate_user(1)

    committed_db_session.refresh(winner)
    committed_db_session.refresh(duplicate)
    assert winner.is_active is True
    assert winner.access_count == 2
    assert duplicate.is_active is True
    assert duplicate.access_count == 3


def test_failure_after_correction_and_conflict_phases_rolls_back_everything(committed_db_session):
    now = datetime.now(timezone.utc)
    winner = LongTermMemory(
        user_id=1,
        category="fact",
        title="Deployment target",
        content="Production runs on Kubernetes",
        confidence=0.9,
        access_count=2,
        tags=[],
        is_active=True,
    )
    duplicate = LongTermMemory(
        user_id=1,
        category="fact",
        title="deployment target",
        content="Production runs on Kubernetes",
        confidence=0.6,
        access_count=3,
        tags=[],
        is_active=True,
    )
    fact = LongTermMemory(
        user_id=1,
        category="fact",
        title="Database engine",
        content="The database engine is PostgreSQL",
        confidence=0.9,
        access_count=0,
        tags=[],
        is_active=True,
    )
    correction = LongTermMemory(
        user_id=1,
        category="correction",
        title="Database engine",
        content="The database engine is SQLite",
        confidence=0.8,
        access_count=0,
        tags=[],
        is_active=True,
    )
    # Add a preference conflict
    committed_db_session.execute(text("DROP INDEX IF EXISTS uq_user_preferences_active"))
    try:
        pref_winner = UserPreference(
            user_id=1, kind="style", key="explanation_depth", value="concise", confidence=0.9, is_active=True
        )
        pref_loser = UserPreference(
            user_id=1, kind="style", key="explanation_depth", value="in_depth", confidence=0.6, is_active=True
        )
        committed_db_session.add_all([pref_winner, pref_loser])
        stale = _stale_memory()
        prunable = _stale_memory(
            title="Prunable",
            is_active=False,
            confidence=0.1,
            last_accessed_at=None,
            updated_at=now - timedelta(days=40),
        )
        committed_db_session.add_all([winner, duplicate, fact, correction, stale, prunable])
        committed_db_session.commit()
        stale_confidence = stale.confidence

        class FailingPruneConsolidator(MemoryConsolidator):
            def _prune_inactive_memories(self, user_id: int):
                raise RuntimeError("injected prune failure")

        with pytest.raises(RuntimeError, match="injected prune failure"):
            FailingPruneConsolidator(committed_db_session).consolidate_user(1)

        committed_db_session.refresh(winner)
        committed_db_session.refresh(duplicate)
        committed_db_session.refresh(fact)
        committed_db_session.refresh(correction)
        committed_db_session.refresh(stale)
        committed_db_session.refresh(pref_winner)
        committed_db_session.refresh(pref_loser)
        assert winner.access_count == 2
        assert duplicate.is_active is True
        assert fact.is_active is True
        assert correction.is_active is True
        assert stale.confidence == stale_confidence
        assert pref_winner.is_active is True
        assert pref_loser.is_active is True
        assert committed_db_session.get(LongTermMemory, prunable.id) is not None
    finally:
        # Deactivate loser before recreating index
        committed_db_session.execute(
            text(
                "UPDATE user_preferences SET is_active = 0 WHERE user_id = 1 AND kind = 'style' AND key = 'explanation_depth' AND confidence < 0.9"
            )
        )
        committed_db_session.commit()
        committed_db_session.execute(
            text(
                "CREATE UNIQUE INDEX uq_user_preferences_active "
                "ON user_preferences (user_id, kind, key) WHERE is_active = 1"
            )
        )
        committed_db_session.commit()


def test_manual_reinforce_is_user_scoped_and_rejects_inactive_rows(db_session):
    memory = LongTermMemory(
        user_id=1,
        category="fact",
        title="Used memory",
        content="Used memory content",
        confidence=0.8,
        access_count=0,
        tags=[],
        is_active=True,
    )
    inactive = LongTermMemory(
        user_id=1,
        category="fact",
        title="Inactive memory",
        content="Inactive memory content",
        confidence=0.8,
        access_count=0,
        tags=[],
        is_active=False,
    )
    db_session.add_all([memory, inactive])
    db_session.commit()
    service = LongTermMemoryService(db_session)

    manual = service.reinforce(1, memory.id)
    usage = service.reinforce(1, memory.id, amount=0.005)

    assert manual is not None
    assert usage is not None
    assert usage.confidence == pytest.approx(0.905)
    assert usage.access_count == 2
    assert usage.last_accessed_at is not None
    assert service.reinforce(2, memory.id) is None
    assert service.reinforce(1, inactive.id) is None
    db_session.refresh(memory)
    assert memory.confidence == pytest.approx(0.905)
    assert memory.access_count == 2


def test_correction_memory_supersedes_fact_with_exact_normalized_title(db_session):
    fact = LongTermMemory(
        user_id=1,
        category="fact",
        title="Database engine",
        content="The database engine is PostgreSQL",
        confidence=0.9,
        access_count=0,
        tags=[],
        is_active=True,
    )
    correction = LongTermMemory(
        user_id=1,
        category="correction",
        title=" database   engine! ",
        content="The database engine is SQLite",
        confidence=0.8,
        access_count=0,
        tags=[],
        is_active=True,
    )
    unrelated = LongTermMemory(
        user_id=1,
        category="fact",
        title="Deployment target",
        content="Production runs on Kubernetes",
        confidence=0.9,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add_all([fact, correction, unrelated])
    db_session.commit()

    report = MemoryConsolidator(db_session).consolidate_user(1)

    db_session.refresh(fact)
    db_session.refresh(correction)
    db_session.refresh(unrelated)
    assert report.corrections_applied == 1
    assert fact.is_active is False
    assert correction.is_active is True
    assert unrelated.is_active is True


def test_correction_vs_correction_keeps_exactly_one_active_winner(db_session):
    fact = LongTermMemory(
        user_id=1,
        category="fact",
        title="Database engine",
        content="The database engine is PostgreSQL",
        confidence=0.9,
        access_count=0,
        tags=[],
        is_active=True,
    )
    weaker = LongTermMemory(
        user_id=1,
        category="correction",
        title="Database engine",
        content="The database engine is MySQL",
        confidence=0.7,
        access_count=0,
        tags=[],
        is_active=True,
    )
    winner = LongTermMemory(
        user_id=1,
        category="correction",
        title=" database   engine! ",
        content="The database engine is SQLite",
        confidence=0.9,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add_all([fact, weaker, winner])
    db_session.commit()

    report = MemoryConsolidator(db_session).consolidate_user(1)

    db_session.refresh(fact)
    db_session.refresh(weaker)
    db_session.refresh(winner)
    assert report.corrections_applied == 2  # one superseded correction + one fact
    assert winner.is_active is True
    assert weaker.is_active is False
    assert fact.is_active is False
    assert db_session.query(LongTermMemory).filter(LongTermMemory.category == "correction").count() == 2


def test_correction_tie_break_prefers_newest_created_at_then_id(db_session):
    now = datetime.now(timezone.utc)
    older = LongTermMemory(
        user_id=1,
        category="correction",
        title="Database engine",
        content="The database engine is MySQL",
        confidence=0.8,
        access_count=0,
        tags=[],
        created_at=now - timedelta(days=2),
        is_active=True,
    )
    newer = LongTermMemory(
        user_id=1,
        category="correction",
        title="Database engine",
        content="The database engine is SQLite",
        confidence=0.8,
        access_count=0,
        tags=[],
        created_at=now - timedelta(days=1),
        is_active=True,
    )
    db_session.add_all([older, newer])
    db_session.commit()

    report = MemoryConsolidator(db_session).consolidate_user(1)

    db_session.refresh(older)
    db_session.refresh(newer)
    assert report.corrections_applied == 1
    assert newer.is_active is True
    assert older.is_active is False


def test_correction_does_not_deactivate_non_fact_rows_with_matching_title(db_session):
    pattern = LongTermMemory(
        user_id=1,
        category="pattern",
        title="Database engine",
        content="User always asks about PostgreSQL",
        confidence=0.9,
        access_count=0,
        tags=[],
        is_active=True,
    )
    correction = LongTermMemory(
        user_id=1,
        category="correction",
        title="Database engine",
        content="The database engine is SQLite",
        confidence=0.8,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add_all([pattern, correction])
    db_session.commit()

    report = MemoryConsolidator(db_session).consolidate_user(1)

    db_session.refresh(pattern)
    db_session.refresh(correction)
    assert report.corrections_applied == 0
    assert pattern.is_active is True
    assert correction.is_active is True


def test_vector_cleanup_deletes_after_commit_for_merged_and_pruned_rows(committed_db_session):
    now = datetime.now(timezone.utc)
    winner = LongTermMemory(
        user_id=1,
        category="fact",
        title="Deployment target",
        content="Production runs on Kubernetes",
        confidence=0.9,
        access_count=0,
        tags=[],
        embedding_id="point-winner",
        is_active=True,
    )
    duplicate = LongTermMemory(
        user_id=1,
        category="fact",
        title="deployment target",
        content="Production runs on Kubernetes",
        confidence=0.6,
        access_count=0,
        tags=[],
        embedding_id="point-duplicate",
        is_active=True,
    )
    prunable = LongTermMemory(
        user_id=1,
        category="fact",
        title="Prunable",
        content="Prunable content",
        confidence=0.1,
        access_count=0,
        tags=[],
        embedding_id="point-prunable",
        is_active=False,
        last_accessed_at=None,
        updated_at=now - timedelta(days=40),
    )
    committed_db_session.add_all([winner, duplicate, prunable])
    committed_db_session.commit()

    vector_db = FakeVectorDB()
    vector_db.watch_session(committed_db_session)
    report = MemoryConsolidator(committed_db_session, vector_db=vector_db).consolidate_user(1)

    assert report.duplicates_merged == 1
    assert report.memories_pruned == 1
    assert vector_db.delete_in_transaction is False
    assert vector_db.deleted == [(MEMORY_COLLECTION, ["point-duplicate", "point-prunable"])]
    committed_db_session.refresh(duplicate)
    assert duplicate.is_active is False


def test_vector_cleanup_deletes_deactivated_correction_targets(db_session):
    fact = LongTermMemory(
        user_id=1,
        category="fact",
        title="Database engine",
        content="The database engine is PostgreSQL",
        confidence=0.9,
        access_count=0,
        tags=[],
        embedding_id="point-fact",
        is_active=True,
    )
    correction = LongTermMemory(
        user_id=1,
        category="correction",
        title="Database engine",
        content="The database engine is SQLite",
        confidence=0.8,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add_all([fact, correction])
    db_session.commit()

    vector_db = FakeVectorDB()
    MemoryConsolidator(db_session, vector_db=vector_db).consolidate_user(1)

    assert vector_db.deleted == [(MEMORY_COLLECTION, ["point-fact"])]


def test_vector_cleanup_failure_does_not_raise_or_undo_commit(db_session):
    winner = LongTermMemory(
        user_id=1,
        category="fact",
        title="Deployment target",
        content="Production runs on Kubernetes",
        confidence=0.9,
        access_count=0,
        tags=[],
        is_active=True,
    )
    duplicate = LongTermMemory(
        user_id=1,
        category="fact",
        title="deployment target",
        content="Production runs on Kubernetes",
        confidence=0.6,
        access_count=0,
        tags=[],
        embedding_id="point-duplicate",
        is_active=True,
    )
    db_session.add_all([winner, duplicate])
    db_session.commit()

    vector_db = FakeVectorDB()
    vector_db.delete_failure = RuntimeError("qdrant down")
    report = MemoryConsolidator(db_session, vector_db=vector_db).consolidate_user(1)

    db_session.refresh(duplicate)
    assert report.duplicates_merged == 1
    assert duplicate.is_active is False


def test_repair_missing_embeddings_backfills_active_rows(db_session):
    memory = LongTermMemory(
        user_id=1,
        category="fact",
        title="Needs embedding",
        content="Needs embedding content",
        confidence=0.8,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add(memory)
    db_session.commit()
    memory_id = memory.id

    vector_db = FakeVectorDB()
    embeddings = FakeEmbeddingService()
    report = MemoryConsolidator(
        db_session,
        vector_db=vector_db,
        embedding_service=embeddings,
        repair_embeddings=True,
    ).consolidate_user(1)

    db_session.refresh(memory)
    assert report.embeddings_repaired == 1
    assert memory.embedding_id == str(memory_point_id(memory_id))
    assert embeddings.calls == ["Needs embedding\nNeeds embedding content"]
    assert vector_db.upserts[0][0] == MEMORY_COLLECTION
    assert vector_db.upserts[0][1][0]["id"] == memory_point_id(memory_id)


def test_repair_missing_embeddings_isolates_per_row_failures(db_session):
    broken = LongTermMemory(
        user_id=1,
        category="fact",
        title="Broken memory",
        content="Broken memory content",
        confidence=0.8,
        access_count=0,
        tags=[],
        is_active=True,
    )
    healthy = LongTermMemory(
        user_id=1,
        category="fact",
        title="Healthy memory",
        content="Healthy memory content",
        confidence=0.8,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add_all([broken, healthy])
    db_session.commit()
    healthy_id = healthy.id

    vector_db = FakeVectorDB()
    embeddings = FakeEmbeddingService(fail_marker="Broken memory")
    report = MemoryConsolidator(
        db_session,
        vector_db=vector_db,
        embedding_service=embeddings,
        repair_embeddings=True,
    ).consolidate_user(1)

    db_session.refresh(broken)
    db_session.refresh(healthy)
    assert report.embeddings_repaired == 1
    assert broken.embedding_id is None
    assert healthy.embedding_id == str(memory_point_id(healthy_id))


def test_repair_missing_embeddings_is_skipped_when_disabled(db_session):
    memory = LongTermMemory(
        user_id=1,
        category="fact",
        title="Needs embedding",
        content="Needs embedding content",
        confidence=0.8,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add(memory)
    db_session.commit()

    vector_db = FakeVectorDB()
    embeddings = FakeEmbeddingService()
    report = MemoryConsolidator(
        db_session,
        vector_db=vector_db,
        embedding_service=embeddings,
        repair_embeddings=False,
    ).consolidate_user(1)

    db_session.refresh(memory)
    assert report.embeddings_repaired == 0
    assert memory.embedding_id is None
    assert vector_db.upserts == []
    assert embeddings.calls == []


def test_forgetting_service_delegates_long_term_and_preference_decay(db_session):
    memory = _stale_memory()
    preference = _stale_preference()
    db_session.add_all([memory, preference])
    db_session.commit()

    result = ForgettingService(db_session).apply_decay(1)

    db_session.refresh(memory)
    db_session.refresh(preference)
    assert result["long_term_decayed"] == 1
    assert result["preferences_decayed"] == 1
    assert memory.confidence == pytest.approx(0.8 * 0.98)
    assert preference.confidence == pytest.approx(0.8 * PREFERENCE_DECAY_MULTIPLIER)


def test_forgetting_service_rolls_back_long_term_decay_when_later_phase_fails(committed_db_session):
    now = datetime.now(timezone.utc)
    memory = _stale_memory()
    preference = _stale_preference()
    prunable = _stale_memory(
        title="Prunable",
        is_active=False,
        confidence=0.1,
        last_accessed_at=None,
        updated_at=now - timedelta(days=40),
    )
    committed_db_session.add_all([memory, preference, prunable])
    committed_db_session.commit()
    memory_confidence = memory.confidence
    preference_confidence = preference.confidence

    class FailingForgettingService(ForgettingService):
        def _decay_semantic(self, user_id: int) -> int:
            raise RuntimeError("injected forgetting failure")

    with pytest.raises(RuntimeError, match="injected forgetting failure"):
        FailingForgettingService(committed_db_session).apply_decay(1)

    committed_db_session.refresh(memory)
    committed_db_session.refresh(preference)
    assert memory.confidence == memory_confidence
    assert preference.confidence == preference_confidence
    assert committed_db_session.get(LongTermMemory, prunable.id) is not None


def test_long_term_service_decay_still_commits_by_default(committed_db_session):
    memory = _stale_memory()
    committed_db_session.add(memory)
    committed_db_session.commit()

    decayed = LongTermMemoryService(committed_db_session).decay(1)

    committed_db_session.refresh(memory)
    assert decayed == 1
    assert memory.confidence == pytest.approx(0.8 * 0.98)


def test_paging_processes_all_rows_beyond_max_consolidation_rows(db_session):
    """501+ stale memories and preferences all decay/prune, not just first 500."""
    now = datetime.now(timezone.utc)
    count = MAX_CONSOLIDATION_ROWS + 10
    # Use completely distinct content to minimize merging
    memories = [
        LongTermMemory(
            user_id=1,
            category="fact",
            title=f"Memory {i:04d}",
            content=f"Unique content for memory {i} with distinct data " + "x" * (i % 50),
            confidence=0.8,
            access_count=0,
            tags=[],
            last_accessed_at=now - timedelta(days=20),
            created_at=now - timedelta(days=30),
            updated_at=now - timedelta(days=20),
            is_active=True,
        )
        for i in range(1, count + 1)
    ]
    preferences = [
        UserPreference(
            user_id=1,
            kind="topic",
            key=f"topic_{i:04d}",
            value=f"value_{i}",
            confidence=0.8,
            last_seen_at=now - timedelta(days=20),
            created_at=now - timedelta(days=30),
            updated_at=now - timedelta(days=20),
            is_active=True,
        )
        for i in range(1, count + 1)
    ]
    db_session.add_all(memories)
    db_session.add_all(preferences)
    db_session.commit()

    # Also add some inactive prunable rows beyond the cap
    prunable_memories = [
        LongTermMemory(
            user_id=1,
            category="fact",
            title=f"Prunable {i:04d}",
            content=f"Prunable content {i}",
            confidence=0.1,
            access_count=0,
            tags=[],
            is_active=False,
            created_at=now - timedelta(days=40),
            updated_at=now - timedelta(days=31),
        )
        for i in range(1, count + 1)
    ]
    prunable_prefs = [
        UserPreference(
            user_id=1,
            kind="topic",
            key=f"prune_{i:04d}",
            value="old",
            confidence=0.1,
            is_active=False,
            created_at=now - timedelta(days=40),
            updated_at=now - timedelta(days=31),
        )
        for i in range(1, count + 1)
    ]
    db_session.add_all(prunable_memories)
    db_session.add_all(prunable_prefs)
    db_session.commit()

    report = MemoryConsolidator(db_session).consolidate_user(1)

    # Total operations should exceed the old 500-row cap, proving paging works
    total_operations = (
        report.duplicates_merged
        + report.memories_decayed
        + report.preferences_decayed
        + report.memories_pruned
        + report.preferences_pruned
    )
    assert total_operations > MAX_CONSOLIDATION_ROWS

    # All prunable rows should have been deleted
    assert report.memories_pruned == count
    assert report.preferences_pruned == count
    # Preferences should all have decayed (they don't merge)
    assert report.preferences_decayed == count

    # Verify by querying - all prunable rows deleted
    pruned_memories = (
        db_session.query(LongTermMemory)
        .filter(
            LongTermMemory.user_id == 1,
            LongTermMemory.is_active.is_(False),
            LongTermMemory.confidence < 0.15,
        )
        .count()
    )
    assert pruned_memories == 0

    pruned_prefs = (
        db_session.query(UserPreference)
        .filter(
            UserPreference.user_id == 1,
            UserPreference.is_active.is_(False),
            UserPreference.confidence < 0.15,
        )
        .count()
    )
    assert pruned_prefs == 0


def test_cross_user_isolation_standalone_passes(db_session):
    """Run the cross-user test in isolation to verify no index leak."""
    now = datetime.now(timezone.utc)
    other_memory = _stale_memory(user_id=2, title="Other user memory", content="Other user memory content")
    other_duplicate = _stale_memory(user_id=2, title="Other user memory", content="Other user memory content")
    other_preference = _stale_preference(user_id=2, key="explanation_depth")
    other_conflict = _stale_preference(user_id=2, key="response_format", value="bullets", confidence=0.7)
    other_inactive = _stale_memory(
        user_id=2,
        title="Other inactive",
        is_active=False,
        confidence=0.1,
        last_accessed_at=None,
        updated_at=now - timedelta(days=40),
    )
    db_session.add_all([other_memory, other_duplicate, other_preference, other_conflict, other_inactive])
    db_session.commit()

    report = MemoryConsolidator(db_session).consolidate_user(1)

    db_session.refresh(other_memory)
    db_session.refresh(other_duplicate)
    db_session.refresh(other_preference)
    db_session.refresh(other_conflict)
    assert report.user_id == 1
    assert report.duplicates_merged == 0
    assert report.preferences_resolved == 0
    assert report.memories_pruned == 0
    assert other_memory.confidence == 0.8
    assert other_memory.is_active is True
    assert other_duplicate.is_active is True
    assert other_preference.confidence == 0.8
    assert other_preference.is_active is True
    assert other_conflict.is_active is True
    assert db_session.get(LongTermMemory, other_inactive.id) is not None
