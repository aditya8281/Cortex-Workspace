"""Tests for v1.03 P01 — memory models and schemas."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from backend.app.db.base import Base
from backend.app.models.interaction.conversation import Conversation
from backend.app.models.interaction.user import User
from backend.app.models.memory.conversation_summary import ConversationSummary
from backend.app.models.memory.episodic import EpisodicMemory
from backend.app.models.memory.memory_graph import MemoryEdge, MemoryNode
from backend.app.models.memory.semantic import SemanticMemory
from backend.app.models.memory.user_preference import UserPreference
from backend.app.models.memory.working import WorkingMemory
from backend.app.schemas.memory.episodic import (
    EpisodicMemoryCreate,
    EpisodicMemoryResponse,
    EpisodicMemoryUpdate,
)
from backend.app.schemas.memory.graph import MemoryEdgeCreate, MemoryNodeCreate
from backend.app.schemas.memory.semantic import SemanticMemoryCreate, SemanticMemoryUpdate
from backend.app.schemas.memory.working import WorkingMemoryCreate, WorkingMemoryUpdate


@pytest.fixture()
def strict_db_session():
    """SQLite session with foreign-key enforcement enabled."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


class TestConversationSummaryModel:
    """Conversation summary model tests."""

    def test_table_name(self):
        assert ConversationSummary.__tablename__ == "conversation_summaries"

    def test_creation_and_defaults(self, strict_db_session):
        db_session = strict_db_session
        user = User(username="summary-user", full_name="Summary User", hashed_password="hash")
        db_session.add(user)
        db_session.flush()
        conversation = Conversation(user_id=user.id)
        db_session.add(conversation)
        db_session.flush()

        summary = ConversationSummary(
            user_id=user.id,
            conversation_id=conversation.id,
            message_from=10,
            message_to=20,
            title="A useful conversation",
            summary="The conversation covered context protocol design.",
        )
        db_session.add(summary)
        db_session.commit()

        assert summary.id is not None
        assert summary.topics == []
        assert summary.embedding_id is None
        assert summary.created_at is not None
        assert summary.updated_at is not None

    def test_message_range_is_unique_per_conversation(self, strict_db_session):
        db_session = strict_db_session
        user = User(username="summary-unique-user", full_name="Summary User", hashed_password="hash")
        db_session.add(user)
        db_session.flush()
        conversation = Conversation(user_id=user.id)
        db_session.add(conversation)
        db_session.flush()

        first = ConversationSummary(
            user_id=user.id,
            conversation_id=conversation.id,
            message_from=10,
            message_to=20,
            title="First summary",
            summary="First body",
        )
        duplicate = ConversationSummary(
            user_id=user.id,
            conversation_id=conversation.id,
            message_from=10,
            message_to=30,
            title="Duplicate summary",
            summary="Duplicate body",
        )
        db_session.add_all([first, duplicate])

        with pytest.raises(IntegrityError):
            db_session.commit()

    def test_conversation_delete_cascades_to_summary(self, strict_db_session):
        db_session = strict_db_session
        user = User(username="summary-cascade-user", full_name="Summary User", hashed_password="hash")
        db_session.add(user)
        db_session.flush()
        conversation = Conversation(user_id=user.id)
        db_session.add(conversation)
        db_session.flush()
        summary = ConversationSummary(
            user_id=user.id,
            conversation_id=conversation.id,
            message_from=10,
            message_to=20,
            title="Cascade summary",
            summary="Cascade body",
        )
        db_session.add(summary)
        db_session.commit()
        summary_id = summary.id

        db_session.delete(conversation)
        db_session.commit()

        assert db_session.get(ConversationSummary, summary_id) is None


class TestUserPreferenceModel:
    """User preference persistence and active-row uniqueness tests."""

    def test_table_name_and_defaults(self, strict_db_session):
        db_session = strict_db_session
        user = User(username="preference-user", full_name="Preference User", hashed_password="hash")
        db_session.add(user)
        db_session.flush()

        preference = UserPreference(
            user_id=user.id,
            kind="style",
            key="explanation_depth",
            value="concise",
            confidence=0.8,
        )
        db_session.add(preference)
        db_session.commit()

        assert UserPreference.__tablename__ == "user_preferences"
        assert preference.id is not None
        assert preference.source == "conversation"
        assert preference.is_active is True
        assert preference.last_seen_at is not None
        assert preference.created_at is not None
        assert preference.updated_at is not None

    def test_only_one_active_row_per_user_kind_and_key(self, strict_db_session):
        db_session = strict_db_session
        user = User(username="preference-unique-user", full_name="Preference User", hashed_password="hash")
        db_session.add(user)
        db_session.flush()

        active = UserPreference(
            user_id=user.id,
            kind="style",
            key="response_format",
            value="bullets",
            confidence=0.7,
        )
        db_session.add(active)
        db_session.commit()

        duplicate = UserPreference(
            user_id=user.id,
            kind="style",
            key="response_format",
            value="prose",
            confidence=0.9,
        )
        db_session.add(duplicate)
        with pytest.raises(IntegrityError):
            db_session.commit()

    def test_inactive_superseded_rows_are_auditable(self, strict_db_session):
        db_session = strict_db_session
        user = User(username="preference-audit-user", full_name="Preference User", hashed_password="hash")
        db_session.add(user)
        db_session.flush()

        db_session.add_all(
            [
                UserPreference(
                    user_id=user.id,
                    kind="constraint",
                    key="no_emoji",
                    value="enabled",
                    confidence=0.8,
                    is_active=False,
                ),
                UserPreference(
                    user_id=user.id,
                    kind="constraint",
                    key="no_emoji",
                    value="enabled",
                    confidence=0.6,
                    is_active=False,
                ),
            ]
        )
        db_session.commit()

        rows = (
            db_session.query(UserPreference)
            .filter(
                UserPreference.user_id == user.id,
                UserPreference.kind == "constraint",
                UserPreference.key == "no_emoji",
            )
            .all()
        )
        assert len(rows) == 2
        assert all(row.is_active is False for row in rows)

    def test_same_key_is_allowed_for_different_users(self, strict_db_session):
        db_session = strict_db_session
        first_user = User(username="preference-user-one", full_name="User One", hashed_password="hash")
        second_user = User(username="preference-user-two", full_name="User Two", hashed_password="hash")
        db_session.add_all([first_user, second_user])
        db_session.flush()

        db_session.add_all(
            [
                UserPreference(
                    user_id=first_user.id,
                    kind="style",
                    key="explanation_depth",
                    value="concise",
                    confidence=0.7,
                ),
                UserPreference(
                    user_id=second_user.id,
                    kind="style",
                    key="explanation_depth",
                    value="in_depth",
                    confidence=0.7,
                ),
            ]
        )
        db_session.commit()

    def test_confidence_must_be_in_range(self, strict_db_session):
        db_session = strict_db_session
        user = User(username="preference-confidence-user", full_name="Preference User", hashed_password="hash")
        db_session.add(user)
        db_session.flush()

        db_session.add(
            UserPreference(
                user_id=user.id,
                kind="style",
                key="tone",
                value="formal",
                confidence=1.1,
            )
        )
        with pytest.raises(IntegrityError):
            db_session.commit()

    def test_user_delete_cascades_to_preference(self, strict_db_session):
        db_session = strict_db_session
        user = User(username="preference-cascade-user", full_name="Preference User", hashed_password="hash")
        db_session.add(user)
        db_session.flush()
        preference = UserPreference(
            user_id=user.id,
            kind="project",
            key="cortex",
            value="memory engine",
            confidence=0.9,
        )
        db_session.add(preference)
        db_session.commit()
        preference_id = preference.id

        db_session.delete(user)
        db_session.commit()

        assert db_session.get(UserPreference, preference_id) is None


class TestEpisodicMemoryModel:
    """Episodic memory model tests."""

    def test_creation(self, db_session):
        memory = EpisodicMemory(
            user_id=1, content="Test experience", importance=0.8, context={"source": "chat"}, emotion="excited"
        )
        db_session.add(memory)
        db_session.commit()
        assert memory.id is not None
        assert memory.content == "Test experience"
        assert memory.importance == 0.8
        assert memory.confidence == 0.5
        assert memory.access_count == 0
        assert memory.recency_score == 1.0

    def test_defaults(self, db_session):
        memory = EpisodicMemory(user_id=1, content="Minimal memory")
        db_session.add(memory)
        db_session.commit()
        assert memory.importance == 0.5
        assert memory.confidence == 0.5
        assert memory.access_count == 0
        assert memory.recency_score == 1.0
        assert memory.context is None
        assert memory.emotion is None
        assert memory.expires_at is None

    def test_user_isolation(self, db_session):
        m1 = EpisodicMemory(user_id=1, content="User 1 memory")
        m2 = EpisodicMemory(user_id=2, content="User 2 memory")
        db_session.add_all([m1, m2])
        db_session.commit()
        results = db_session.query(EpisodicMemory).filter(EpisodicMemory.user_id == 1).all()
        assert len(results) == 1
        assert results[0].content == "User 1 memory"

    def test_json_context(self, db_session):
        ctx = {"source": "chat", "trigger": "question", "env": "terminal"}
        memory = EpisodicMemory(user_id=1, content="Context test", context=ctx)
        db_session.add(memory)
        db_session.commit()
        assert memory.context == ctx


class TestSemanticMemoryModel:
    """Semantic memory model tests."""

    def test_creation(self, db_session):
        memory = SemanticMemory(user_id=1, content="Python is a language", category="fact", source="user_input")
        db_session.add(memory)
        db_session.commit()
        assert memory.id is not None
        assert memory.category == "fact"
        assert memory.source == "user_input"
        assert memory.confidence == 0.5

    def test_defaults(self, db_session):
        memory = SemanticMemory(user_id=1, content="Minimal semantic")
        db_session.add(memory)
        db_session.commit()
        assert memory.confidence == 0.5
        assert memory.access_count == 0
        assert memory.category is None
        assert memory.source is None

    def test_user_isolation(self, db_session):
        m1 = SemanticMemory(user_id=1, content="User 1 fact")
        m2 = SemanticMemory(user_id=2, content="User 2 fact")
        db_session.add_all([m1, m2])
        db_session.commit()
        results = db_session.query(SemanticMemory).filter(SemanticMemory.user_id == 1).all()
        assert len(results) == 1


class TestWorkingMemoryModel:
    """Working memory model tests."""

    def test_creation(self, db_session):
        memory = WorkingMemory(
            user_id=1,
            session_id="test-session-uuid",
            content="Current task",
            slot="active",
            priority=5,
            expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1),
        )
        db_session.add(memory)
        db_session.commit()
        assert memory.id is not None
        assert memory.slot == "active"
        assert memory.session_id == "test-session-uuid"
        assert memory.expires_at is not None

    def test_session_isolation(self, db_session):
        now = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)
        m1 = WorkingMemory(user_id=1, session_id="session-a", content="A", expires_at=now)
        m2 = WorkingMemory(user_id=1, session_id="session-b", content="B", expires_at=now)
        db_session.add_all([m1, m2])
        db_session.commit()
        results = (
            db_session.query(WorkingMemory)
            .filter(WorkingMemory.user_id == 1, WorkingMemory.session_id == "session-a")
            .all()
        )
        assert len(results) == 1

    def test_slot_values(self, db_session):
        now = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)
        for slot in ("active", "buffer", "archive"):
            memory = WorkingMemory(
                user_id=1, session_id=f"sess-{slot}", content=f"Item {slot}", slot=slot, expires_at=now
            )
            db_session.add(memory)
        db_session.commit()
        results = db_session.query(WorkingMemory).filter(WorkingMemory.user_id == 1).all()
        assert len(results) == 3


class TestMemoryNodeModel:
    """Memory graph node tests."""

    def test_creation(self, db_session):
        node = MemoryNode(user_id=1, memory_type="episodic", memory_id=1, label="Test node")
        db_session.add(node)
        db_session.commit()
        assert node.id is not None
        assert node.memory_type == "episodic"

    def test_unique_constraint(self, db_session):
        n1 = MemoryNode(user_id=1, memory_type="episodic", memory_id=1, label="N1")
        n2 = MemoryNode(user_id=1, memory_type="episodic", memory_id=1, label="N2")
        db_session.add_all([n1, n2])
        with pytest.raises(IntegrityError):
            db_session.commit()


class TestMemoryEdgeModel:
    """Memory graph edge tests."""

    def test_creation(self, db_session):
        n1 = MemoryNode(user_id=1, memory_type="episodic", memory_id=1, label="N1")
        n2 = MemoryNode(user_id=1, memory_type="semantic", memory_id=1, label="N2")
        db_session.add_all([n1, n2])
        db_session.commit()

        edge = MemoryEdge(source_id=n1.id, target_id=n2.id, edge_type="related_to", weight=0.7)
        db_session.add(edge)
        db_session.commit()
        assert edge.id is not None
        assert edge.weight == 0.7
        assert edge.edge_type == "related_to"


class TestEpisodicSchemaValidation:
    """Episodic memory Pydantic schema tests."""

    def test_create_valid(self):
        schema = EpisodicMemoryCreate(content="Test", importance=0.8)
        assert schema.content == "Test"
        assert schema.importance == 0.8

    def test_create_invalid_importance(self):
        with pytest.raises(ValidationError):
            EpisodicMemoryCreate(content="Test", importance=1.5)

    def test_create_empty_content(self):
        with pytest.raises(ValidationError):
            EpisodicMemoryCreate(content="")

    def test_create_secret_rejection(self):
        with pytest.raises(ValidationError):
            EpisodicMemoryCreate(content="api_key=sk-1234567890abcdef1234")

    def test_create_password_rejection(self):
        with pytest.raises(ValidationError):
            EpisodicMemoryCreate(content="password=hunter2")

    def test_update_partial(self):
        schema = EpisodicMemoryUpdate(content="Updated")
        assert schema.content == "Updated"
        assert schema.emotion is None

    def test_response_from_attributes(self):
        data = {
            "id": 1,
            "user_id": 1,
            "content": "Test",
            "context": None,
            "emotion": None,
            "importance": 0.5,
            "confidence": 0.5,
            "access_count": 0,
            "last_accessed": None,
            "created_at": datetime.now(timezone.utc).replace(tzinfo=None),
            "updated_at": None,
            "recency_score": 1.0,
        }
        resp = EpisodicMemoryResponse(**data)
        assert resp.id == 1


class TestSemanticSchemaValidation:
    """Semantic memory Pydantic schema tests."""

    def test_category_normalization(self):
        schema = SemanticMemoryCreate(content="Test", category="  User  Preference  ")
        assert schema.category == "user_preference"

    def test_category_hyphen(self):
        schema = SemanticMemoryCreate(content="Test", category="my-category")
        assert schema.category == "my_category"

    def test_update_category(self):
        schema = SemanticMemoryUpdate(content="Updated", category="FACT")
        assert schema.category == "fact"


class TestWorkingSchemaValidation:
    """Working memory Pydantic schema tests."""

    def test_valid_slot(self):
        schema = WorkingMemoryCreate(session_id="test", content="Test", slot="active")
        assert schema.slot == "active"

    def test_invalid_slot(self):
        with pytest.raises(ValidationError):
            WorkingMemoryCreate(session_id="test", content="Test", slot="invalid")

    def test_update_slot_valid(self):
        schema = WorkingMemoryUpdate(slot="buffer")
        assert schema.slot == "buffer"

    def test_update_slot_invalid(self):
        with pytest.raises(ValidationError):
            WorkingMemoryUpdate(slot="nope")


class TestGraphSchemaValidation:
    """Graph node/edge Pydantic schema tests."""

    def test_node_valid_type(self):
        schema = MemoryNodeCreate(memory_type="episodic", memory_id=1, label="Test")
        assert schema.memory_type == "episodic"

    def test_node_invalid_type(self):
        with pytest.raises(ValidationError):
            MemoryNodeCreate(memory_type="invalid", memory_id=1, label="Test")

    def test_edge_creation(self):
        schema = MemoryEdgeCreate(source_id=1, target_id=2, edge_type="related_to", weight=0.7)
        assert schema.weight == 0.7
        assert schema.edge_type == "related_to"

    def test_edge_invalid_weight(self):
        with pytest.raises(ValidationError):
            MemoryEdgeCreate(source_id=1, target_id=2, edge_type="test", weight=1.5)
