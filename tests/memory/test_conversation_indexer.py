"""Behavior tests for conversation summary indexing."""

from __future__ import annotations

import asyncio
from uuid import UUID

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.agents.token_counter import count_tokens
from backend.app.db.base import Base
from backend.app.models.interaction.conversation import Conversation, ConversationMessage
from backend.app.models.interaction.user import User
from backend.app.models.memory.conversation_summary import ConversationSummary
from backend.app.models.memory.long_term_memory import LongTermMemory
from backend.app.services.memory import conversation_index as conversation_index_module
from backend.app.services.memory.conversation_index import ConversationIndexer


class _Embedder:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.texts: list[str] = []

    def embed_strict(self, text: str) -> list[float]:
        if self.fail:
            raise RuntimeError("embedding unavailable")
        self.texts.append(text)
        return [0.1] * 768


class _VectorDB:
    def __init__(self, succeed: bool = True) -> None:
        self.succeed = succeed
        self.points: list[dict] = []

    def upsert(self, collection: str, points: list[dict]) -> bool:
        self.points.extend(points)
        return self.succeed


class _FailingVectorDB(_VectorDB):
    def __init__(self, failure_mode: str) -> None:
        super().__init__(succeed=False)
        self.failure_mode = failure_mode

    def upsert(self, collection: str, points: list[dict]) -> bool:
        if not self.succeed:
            if self.failure_mode == "raises":
                raise RuntimeError("Qdrant unavailable")
            return False
        self.points.extend(points)
        return True


@pytest.fixture()
def indexer_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _conversation(session, username: str = "index-user"):
    user = User(username=username, full_name="Index User", hashed_password="hash")
    session.add(user)
    session.flush()
    conversation = Conversation(user_id=user.id, title="Memory design")
    session.add(conversation)
    session.flush()
    return user, conversation


def _add_messages(session, conversation, contents: list[tuple[str, str]]):
    for role, content in contents:
        session.add(
            ConversationMessage(
                conversation_id=conversation.id,
                role=role,
                content=content,
                tokens=len(content) // 4,
            )
        )
    session.commit()


@pytest.mark.asyncio
async def test_indexes_summary_once_and_embeds_user_scoped_point(indexer_db) -> None:
    session = indexer_db
    user, conversation = _conversation(session)
    _add_messages(
        session,
        conversation,
        [
            ("user", "Cortex uses PostgreSQL summaries and Qdrant vectors."),
            ("assistant", "Understood. Cross-chat recall will combine both."),
        ],
    )
    embedder = _Embedder()
    vector_db = _VectorDB()

    async def summarize(messages):
        return {
            "title": "Cross-chat memory",
            "summary": "Cortex stores PostgreSQL summaries and Qdrant vectors.",
            "topics": ["memory", "qdrant"],
        }

    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=embedder,
        vector_db=vector_db,
    )
    first = await indexer.index_conversation(conversation.id, user.id)
    second = await indexer.index_conversation(conversation.id, user.id)

    assert first is not None
    assert second is not None
    assert first.id == second.id
    assert session.query(ConversationSummary).count() == 1
    summary = session.query(ConversationSummary).one()
    assert summary.user_id == user.id
    assert summary.embedding_id is not None
    assert vector_db.points[0]["payload"]["user_id"] == user.id
    assert vector_db.points[0]["payload"]["conversation_id"] == conversation.id
    assert str(vector_db.points[0]["id"]) == summary.embedding_id
    assert isinstance(UUID(summary.embedding_id), UUID)
    assert not summary.embedding_id.startswith("summary-")


@pytest.mark.asyncio
async def test_new_messages_create_next_summary_block(indexer_db) -> None:
    session = indexer_db
    user, conversation = _conversation(session)
    _add_messages(
        session,
        conversation,
        [("user", "First fact"), ("assistant", "First answer")],
    )

    async def summarize(messages):
        return {"title": "Block", "summary": " ".join(m.content for m in messages), "topics": []}

    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(),
    )
    first = await indexer.index_conversation(conversation.id, user.id)
    _add_messages(
        session,
        conversation,
        [("user", "Second fact"), ("assistant", "Second answer")],
    )
    second = await indexer.index_conversation(conversation.id, user.id)

    assert first is not None
    assert second is not None
    assert first.id != second.id
    assert second.message_from > first.message_to


@pytest.mark.asyncio
async def test_embedding_failure_keeps_summary_without_embedding_id(indexer_db) -> None:
    session = indexer_db
    user, conversation = _conversation(session)
    _add_messages(
        session,
        conversation,
        [("user", "Durable fact"), ("assistant", "Durable answer")],
    )

    async def summarize(messages):
        return {"title": "Durable", "summary": "Durable summary", "topics": []}

    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=_Embedder(fail=True),
        vector_db=_VectorDB(),
    )
    summary = await indexer.index_conversation(conversation.id, user.id)

    assert summary is not None
    assert summary.embedding_id is None
    assert session.query(ConversationSummary).count() == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_mode", ["false", "raises"])
async def test_qdrant_failure_keeps_summary_and_repairs_later(
    indexer_db,
    failure_mode: str,
) -> None:
    session = indexer_db
    user, conversation = _conversation(session, f"qdrant-failure-{failure_mode}")
    _add_messages(
        session,
        conversation,
        [
            ("user", "Qdrant failure question"),
            ("assistant", "Qdrant failure answer"),
        ],
    )

    async def summarize(messages):
        return {
            "title": "Qdrant failure",
            "summary": "Qdrant failure summary",
            "topics": [],
        }

    vector_db = _FailingVectorDB(failure_mode)
    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=_Embedder(),
        vector_db=vector_db,
    )
    summary = await indexer.index_conversation(conversation.id, user.id)

    assert summary is not None
    session.expire_all()
    persisted = session.query(ConversationSummary).one()
    assert persisted.embedding_id is None

    vector_db.succeed = True
    await indexer.index_pending(limit=10)

    session.expire_all()
    repaired = session.query(ConversationSummary).one()
    assert repaired.embedding_id == str(conversation_index_module.summary_point_id(repaired.id))
    assert repaired.embedding_id is not None


@pytest.mark.asyncio
async def test_unexpected_summarizer_failure_leaves_range_unindexed(indexer_db) -> None:
    session = indexer_db
    user, conversation = _conversation(session)
    _add_messages(
        session,
        conversation,
        [("user", "Unindexed fact"), ("assistant", "Unindexed answer")],
    )

    async def summarize(messages):
        raise RuntimeError("LLM unavailable")

    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(),
    )

    with pytest.raises(RuntimeError, match="LLM unavailable"):
        await indexer.index_conversation(conversation.id, user.id)
    assert session.in_transaction() is False
    assert session.query(ConversationSummary).count() == 0


@pytest.mark.asyncio
async def test_conversation_owner_is_required(indexer_db) -> None:
    session = indexer_db
    user, conversation = _conversation(session, "owner-user")
    _add_messages(
        session,
        conversation,
        [("user", "Private fact"), ("assistant", "Private answer")],
    )

    async def summarize(messages):
        return {"title": "Private", "summary": "Private summary", "topics": []}

    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(),
    )
    result = await indexer.index_conversation(conversation.id, user.id + 1)

    assert result is None
    assert session.query(ConversationSummary).count() == 0


@pytest.mark.asyncio
async def test_indexes_only_complete_user_assistant_ranges(indexer_db) -> None:
    session = indexer_db
    user, conversation = _conversation(session, "range-user")
    _add_messages(
        session,
        conversation,
        [
            ("assistant", "Orphaned assistant message"),
            ("user", "Complete question"),
            ("assistant", "Complete answer"),
            ("user", "Incomplete next question"),
        ],
    )
    captured_roles: list[str] = []

    async def summarize(messages):
        captured_roles.extend(message.role for message in messages)
        return {"title": "Range", "summary": "Complete range summary", "topics": []}

    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(),
    )
    summary = await indexer.index_conversation(conversation.id, user.id)

    assert summary is not None
    assert captured_roles == ["user", "assistant"]
    assert summary.message_from < summary.message_to


@pytest.mark.asyncio
async def test_summary_input_block_has_fixed_token_bound(indexer_db) -> None:
    session = indexer_db
    user, conversation = _conversation(session, "bounded-user")
    _add_messages(
        session,
        conversation,
        [
            ("user", "memory design " * 5000),
            ("assistant", "qdrant indexing " * 5000),
        ],
    )
    captured_tokens = 0

    async def summarize(messages):
        nonlocal captured_tokens
        captured_tokens = sum(count_tokens(message.content) for message in messages)
        return {"title": "Bounded", "summary": "Bounded summary", "topics": []}

    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(),
    )
    summary = await indexer.index_conversation(conversation.id, user.id)

    assert summary is not None
    assert captured_tokens <= conversation_index_module.MAX_SUMMARY_INPUT_TOKENS


@pytest.mark.asyncio
async def test_oversized_complete_turn_is_clipped_without_mutating_messages(indexer_db) -> None:
    session = indexer_db
    user, conversation = _conversation(session, "oversized-turn-user")
    source_messages = [("user", f"Question {index}") for index in range(45)]
    source_messages.append(("assistant", "Final answer"))
    _add_messages(session, conversation, source_messages)
    persisted_before = [
        (message.id, message.role, message.content)
        for message in session.query(ConversationMessage)
        .filter(ConversationMessage.conversation_id == conversation.id)
        .order_by(ConversationMessage.id)
        .all()
    ]
    captured: list = []

    async def summarize(messages):
        captured.extend(messages)
        return {
            "title": "Oversized turn",
            "summary": "Oversized turn summary",
            "topics": [],
        }

    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(),
    )
    summary = await indexer.index_conversation(conversation.id, user.id)

    assert summary is not None
    assert len(captured) == conversation_index_module.MAX_SUMMARY_MESSAGES
    expected_clip = [
        *(content for _, content in source_messages[:20]),
        *(content for _, content in source_messages[-20:]),
    ]
    assert [message.content for message in captured] == expected_clip
    assert captured[0].role == "user"
    assert captured[-1].role == "assistant"
    assert captured[0].id == persisted_before[0][0]
    assert captured[-1].id == persisted_before[-1][0]
    assert summary.message_from == persisted_before[0][0]
    assert summary.message_to == persisted_before[-1][0]
    assert [
        (message.id, message.role, message.content)
        for message in session.query(ConversationMessage)
        .filter(ConversationMessage.conversation_id == conversation.id)
        .order_by(ConversationMessage.id)
        .all()
    ] == persisted_before


@pytest.mark.asyncio
async def test_invalid_summary_schema_uses_deterministic_fallback(indexer_db) -> None:
    session = indexer_db
    user, conversation = _conversation(session, "schema-user")
    _add_messages(
        session,
        conversation,
        [
            ("user", "The durable fact is PostgreSQL"),
            ("assistant", "Acknowledged"),
        ],
    )

    async def summarize(messages):
        return {
            "title": "Invalid schema",
            "summary": "Invalid schema",
            "topics": "not-a-list",
        }

    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(),
    )
    summary = await indexer.index_conversation(conversation.id, user.id)

    assert summary is not None
    assert summary.summary != "Invalid schema"
    assert "durable fact" in summary.summary.lower()
    assert summary.topics == []


@pytest.mark.asyncio
async def test_pending_batch_selects_only_conversations_with_new_messages(indexer_db) -> None:
    from datetime import datetime, timezone

    session = indexer_db
    user = User(username="pending-user", full_name="Pending User", hashed_password="hash")
    session.add(user)
    session.flush()

    def add_conversation(title: str, updated_at: datetime):
        conversation = Conversation(user_id=user.id, title=title, updated_at=updated_at)
        session.add(conversation)
        session.flush()
        return conversation

    newest = datetime(2026, 1, 3, tzinfo=timezone.utc)
    middle = datetime(2026, 1, 2, tzinfo=timezone.utc)
    oldest = datetime(2026, 1, 1, tzinfo=timezone.utc)
    current_newest = add_conversation("Already indexed newest", newest)
    current_middle = add_conversation("Already indexed middle", middle)
    pending = add_conversation("Needs indexing", oldest)

    for conversation in (current_newest, current_middle, pending):
        _add_messages(
            session,
            conversation,
            [("user", f"Question for {conversation.title}"), ("assistant", "Answer")],
        )

    for conversation in (current_newest, current_middle):
        message_ids = [
            message.id
            for message in session.query(ConversationMessage)
            .filter(ConversationMessage.conversation_id == conversation.id)
            .order_by(ConversationMessage.id)
            .all()
        ]
        session.add(
            ConversationSummary(
                user_id=user.id,
                conversation_id=conversation.id,
                message_from=message_ids[0],
                message_to=message_ids[-1],
                title="Already indexed",
                summary="Already indexed summary",
                topics=[],
                embedding_id="already-embedded",
            )
        )
    session.commit()

    async def summarize(messages):
        return {
            "title": "Pending conversation",
            "summary": "Pending conversation summary",
            "topics": [],
        }

    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(),
    )
    indexed = await indexer.index_pending(limit=1)

    assert len(indexed) == 1
    assert indexed[0].conversation_id == pending.id


@pytest.mark.asyncio
async def test_pending_batch_skips_incomplete_candidates_before_ready_conversation(indexer_db) -> None:
    from datetime import datetime, timezone

    session = indexer_db
    user = User(username="fair-progress-user", full_name="Fair Progress", hashed_password="hash")
    session.add(user)
    session.flush()

    for index in range(5):
        conversation = Conversation(
            user_id=user.id,
            title=f"Incomplete candidate {index}",
            updated_at=datetime(2026, 1, index + 1, tzinfo=timezone.utc),
        )
        session.add(conversation)
        session.flush()
        _add_messages(
            session,
            conversation,
            [
                ("user", f"Indexed question {index}"),
                ("assistant", f"Indexed answer {index}"),
            ],
        )
        message_ids = [
            message.id
            for message in session.query(ConversationMessage)
            .filter(ConversationMessage.conversation_id == conversation.id)
            .order_by(ConversationMessage.id)
            .all()
        ]
        session.add(
            ConversationSummary(
                user_id=user.id,
                conversation_id=conversation.id,
                message_from=message_ids[0],
                message_to=message_ids[-1],
                title="Indexed prefix",
                summary="Indexed prefix",
                topics=[],
                embedding_id="already-embedded",
            )
        )
        session.commit()
        _add_messages(
            session,
            conversation,
            [("user", f"Trailing incomplete question {index}")],
        )

    ready = Conversation(
        user_id=user.id,
        title="Ready behind incomplete candidates",
        updated_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
    )
    session.add(ready)
    session.flush()
    _add_messages(
        session,
        ready,
        [("user", "Ready question"), ("assistant", "Ready answer")],
    )

    async def summarize(messages):
        return {
            "title": "Ready summary",
            "summary": "Ready summary",
            "topics": [],
        }

    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(),
    )
    indexed = await indexer.index_pending(limit=1)

    assert len(indexed) == 1
    assert indexed[0].conversation_id == ready.id


@pytest.mark.asyncio
async def test_pending_batch_is_bounded_across_multiple_message_ranges(indexer_db) -> None:
    session = indexer_db
    user, conversation = _conversation(session, "multi-range-user")
    messages = []
    for index in range(45):
        messages.extend(
            [
                ("user", f"Question {index}"),
                ("assistant", f"Answer {index}"),
            ]
        )
    _add_messages(session, conversation, messages)

    async def summarize(block):
        return {
            "title": "Range",
            "summary": " ".join(message.content for message in block),
            "topics": [],
        }

    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(),
    )
    indexed = await indexer.index_pending(limit=3)

    assert len(indexed) == 3
    assert len({summary.conversation_id for summary in indexed}) == 1
    assert [summary.message_from for summary in indexed] == sorted(summary.message_from for summary in indexed)


@pytest.mark.asyncio
async def test_backfill_batch_repairs_pending_summaries_and_active_memories(indexer_db, monkeypatch) -> None:
    from sqlalchemy.orm import Session, sessionmaker

    session = indexer_db
    user, conversation = _conversation(session, "repair-user")
    _add_messages(
        session,
        conversation,
        [
            ("user", "First durable fact"),
            ("assistant", "First answer"),
        ],
    )
    first_message_ids = [
        message.id
        for message in session.query(ConversationMessage)
        .filter(ConversationMessage.conversation_id == conversation.id)
        .order_by(ConversationMessage.id)
        .all()
    ]
    old_summary = ConversationSummary(
        user_id=user.id,
        conversation_id=conversation.id,
        message_from=first_message_ids[0],
        message_to=first_message_ids[-1],
        title="Old summary",
        summary="Old summary needs an embedding",
        topics=["memory"],
        embedding_id=None,
    )
    active_memory = LongTermMemory(
        user_id=user.id,
        category="fact",
        title="Active memory",
        content="Active memory needs an embedding",
        confidence=0.9,
        embedding_id=None,
        is_active=True,
    )
    inactive_memory = LongTermMemory(
        user_id=user.id,
        category="fact",
        title="Inactive memory",
        content="Inactive memory stays untouched",
        confidence=0.4,
        embedding_id=None,
        is_active=False,
    )
    session.add_all([old_summary, active_memory, inactive_memory])
    session.commit()
    _add_messages(
        session,
        conversation,
        [
            ("user", "Second durable fact"),
            ("assistant", "Second answer"),
        ],
    )

    vector_db = _VectorDB()

    async def summarize(_self, messages):
        return {
            "title": "New summary",
            "summary": "New summary for pending range",
            "topics": [],
        }

    monkeypatch.setattr(conversation_index_module.ConversationIndexer, "_summarize_with_llm", summarize)
    monkeypatch.setattr(conversation_index_module, "get_embedding_service", lambda: _Embedder())
    monkeypatch.setattr(conversation_index_module, "get_vector_db", lambda: vector_db)

    created_sessions: list[Session] = []

    class _TrackedSession(Session):
        was_closed = False

        def close(self) -> None:
            self.was_closed = True
            super().close()

    factory = sessionmaker(
        bind=session.get_bind(),
        class_=_TrackedSession,
        autocommit=False,
        autoflush=False,
    )

    def create_session() -> Session:
        created = factory()
        created_sessions.append(created)
        return created

    indexed = await conversation_index_module.run_conversation_index_backfill(
        session_factory=create_session,
        limit=10,
    )

    assert len(created_sessions) == 1
    assert created_sessions[0] is not session
    assert created_sessions[0].was_closed is True
    assert len(indexed) == 1
    assert indexed[0].conversation_id == conversation.id

    session.expire_all()
    summaries = session.query(ConversationSummary).order_by(ConversationSummary.id).all()
    assert all(item.embedding_id is not None for item in summaries)
    assert session.query(LongTermMemory).filter_by(id=active_memory.id).one().embedding_id is not None
    assert session.query(LongTermMemory).filter_by(id=inactive_memory.id).one().embedding_id is None
    assert all(point["payload"]["user_id"] == user.id for point in vector_db.points)


@pytest.mark.asyncio
async def test_pending_repairs_are_user_scoped(indexer_db) -> None:
    session = indexer_db
    owner, owner_conversation = _conversation(session, "repair-owner")
    other, other_conversation = _conversation(session, "repair-other")

    for user, conversation in (
        (owner, owner_conversation),
        (other, other_conversation),
    ):
        _add_messages(
            session,
            conversation,
            [
                ("user", f"Question for {user.username}"),
                ("assistant", "Answer"),
            ],
        )
        message_ids = [
            message.id
            for message in session.query(ConversationMessage)
            .filter(ConversationMessage.conversation_id == conversation.id)
            .order_by(ConversationMessage.id)
            .all()
        ]
        session.add(
            ConversationSummary(
                user_id=user.id,
                conversation_id=conversation.id,
                message_from=message_ids[0],
                message_to=message_ids[-1],
                title="Needs repair",
                summary="Needs repair",
                topics=[],
                embedding_id=None,
            )
        )
        session.add(
            LongTermMemory(
                user_id=user.id,
                category="fact",
                title=f"Memory for {user.username}",
                content="Needs repair",
                confidence=0.8,
                embedding_id=None,
                is_active=True,
            )
        )
    session.commit()

    async def summarize(_messages):
        return {"title": "Unexpected", "summary": "Unexpected", "topics": []}

    vector_db = _VectorDB()
    indexer = ConversationIndexer(
        session,
        summarizer=summarize,
        embedding_service=_Embedder(),
        vector_db=vector_db,
    )
    await indexer.index_pending(user_id=owner.id, limit=10)

    owner_summary = session.query(ConversationSummary).filter_by(user_id=owner.id).one()
    other_summary = session.query(ConversationSummary).filter_by(user_id=other.id).one()
    owner_memory = session.query(LongTermMemory).filter_by(user_id=owner.id).one()
    other_memory = session.query(LongTermMemory).filter_by(user_id=other.id).one()
    assert owner_summary.embedding_id is not None
    assert owner_memory.embedding_id is not None
    assert other_summary.embedding_id is None
    assert other_memory.embedding_id is None
    assert all(point["payload"]["user_id"] == owner.id for point in vector_db.points)


@pytest.mark.asyncio
async def test_reply_background_index_uses_and_closes_fresh_session(indexer_db, monkeypatch) -> None:
    from sqlalchemy.orm import Session, sessionmaker

    session = indexer_db
    user, conversation = _conversation(session, "background-user")
    _add_messages(
        session,
        conversation,
        [
            ("user", "Background question"),
            ("assistant", "Background answer"),
        ],
    )

    async def summarize(_self, messages):
        return {
            "title": "Background summary",
            "summary": "Background summary text",
            "topics": [],
        }

    monkeypatch.setattr(conversation_index_module.ConversationIndexer, "_summarize_with_llm", summarize)
    monkeypatch.setattr(conversation_index_module, "get_embedding_service", lambda: _Embedder())
    monkeypatch.setattr(conversation_index_module, "get_vector_db", lambda: _VectorDB())

    created_sessions: list[Session] = []

    class _TrackedSession(Session):
        was_closed = False

        def close(self) -> None:
            self.was_closed = True
            super().close()

    factory = sessionmaker(bind=session.get_bind(), class_=_TrackedSession)

    def create_session() -> Session:
        created = factory()
        created_sessions.append(created)
        return created

    summary = await conversation_index_module.index_conversation_background(
        conversation.id,
        user.id,
        session_factory=create_session,
    )

    assert summary is not None
    assert len(created_sessions) == 1
    assert created_sessions[0] is not session
    assert created_sessions[0].was_closed is True
    assert session.query(ConversationSummary).count() == 1


@pytest.mark.asyncio
async def test_background_index_failure_leaves_range_unindexed(indexer_db, monkeypatch) -> None:
    from sqlalchemy.orm import sessionmaker

    session = indexer_db
    user, conversation = _conversation(session, "background-failure-user")
    _add_messages(
        session,
        conversation,
        [
            ("user", "Question that cannot be summarized"),
            ("assistant", "Answer that cannot be summarized"),
        ],
    )

    async def summarize(_self, messages):
        raise RuntimeError("injected summarizer failure")

    monkeypatch.setattr(conversation_index_module.ConversationIndexer, "_summarize_with_llm", summarize)
    monkeypatch.setattr(conversation_index_module, "get_embedding_service", lambda: _Embedder())
    monkeypatch.setattr(conversation_index_module, "get_vector_db", lambda: _VectorDB())
    factory = sessionmaker(bind=session.get_bind())

    result = await conversation_index_module.index_conversation_background(
        conversation.id,
        user.id,
        session_factory=factory,
    )

    assert result is None
    assert session.query(ConversationSummary).count() == 0


@pytest.mark.asyncio
async def test_production_summarizer_failure_uses_deterministic_fallback(indexer_db, monkeypatch) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager

    session = indexer_db
    user, conversation = _conversation(session, "production-fallback-user")
    _add_messages(
        session,
        conversation,
        [
            ("user", "The production fallback must retain this durable fact"),
            ("assistant", "Acknowledged"),
        ],
    )

    async def _failed_chat(*_args, **_kwargs):
        raise RuntimeError("LLM provider unavailable")

    monkeypatch.setattr(llm_manager, "chat", _failed_chat)
    indexer = ConversationIndexer(
        session,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(),
    )

    summary = await indexer.index_conversation(conversation.id, user.id)

    assert summary is not None
    assert "durable fact" in summary.summary.lower()
    assert summary.title


@pytest.mark.asyncio
async def test_production_fallback_is_deterministically_bounded(indexer_db, monkeypatch) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager

    session = indexer_db
    user, conversation = _conversation(session, "bounded-fallback-user")
    _add_messages(
        session,
        conversation,
        [
            ("user", "durablefact " * 1000),
            ("assistant", "Acknowledged"),
        ],
    )

    async def _failed_chat(*_args, **_kwargs):
        raise RuntimeError("LLM provider unavailable")

    monkeypatch.setattr(llm_manager, "chat", _failed_chat)
    indexer = ConversationIndexer(
        session,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(),
    )

    summary = await indexer.index_conversation(conversation.id, user.id)

    assert summary is not None
    assert count_tokens(summary.summary) <= conversation_index_module.MAX_SUMMARY_TOKENS
    assert summary.title != "Conversation summary"
    assert "durablefact" in summary.title


@pytest.mark.asyncio
async def test_production_summarizer_requests_strict_json_schema(indexer_db, monkeypatch) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse

    session = indexer_db
    user, conversation = _conversation(session, "strict-schema-user")
    _add_messages(
        session,
        conversation,
        [
            ("user", "Schema question"),
            ("assistant", "Schema answer"),
        ],
    )
    captured: list[dict] = []

    async def _chat(messages, **kwargs):
        captured.append({"messages": messages, **kwargs})
        return LLMResponse(
            content='{"title":"Schema","summary":"Schema summary","topics":["schema"]}',
            model="test-model",
        )

    monkeypatch.setattr(llm_manager, "chat", _chat)
    indexer = ConversationIndexer(
        session,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(),
    )

    summary = await indexer.index_conversation(conversation.id, user.id)

    assert summary is not None
    assert len(captured) == 1
    system_prompt = captured[0]["messages"][0].content
    assert '"additionalProperties": false' in system_prompt
    assert '"required"' in system_prompt
    assert captured[0]["max_tokens"] == 300


def test_reply_index_jobs_are_disabled_under_pytest() -> None:
    factory_called = False

    def create_session():
        nonlocal factory_called
        factory_called = True
        raise AssertionError("background job must not start under pytest")

    task = conversation_index_module.schedule_conversation_index(
        1,
        1,
        session_factory=create_session,
    )

    assert task is None
    assert factory_called is False


@pytest.mark.asyncio
async def test_reply_index_tasks_cancel_and_await_on_shutdown(monkeypatch) -> None:
    started = asyncio.Event()
    finalized = asyncio.Event()

    async def _background_index(*_args, **_kwargs):
        try:
            started.set()
            await asyncio.Event().wait()
        finally:
            finalized.set()
        return None

    monkeypatch.setattr(conversation_index_module, "background_jobs_enabled", lambda: True)
    monkeypatch.setattr(conversation_index_module, "index_conversation_background", _background_index)

    task = conversation_index_module.schedule_conversation_index(1, 1)
    assert task is not None
    await started.wait()

    await conversation_index_module.cancel_conversation_index_tasks()

    assert task.cancelled() is True
    assert finalized.is_set() is True
    assert not conversation_index_module._CONVERSATION_INDEX_TASKS


@pytest.mark.asyncio
async def test_reply_schedules_indexing_after_done_and_ignores_failure(indexer_db, monkeypatch) -> None:
    from sqlalchemy.orm import sessionmaker

    from backend.app.api.v1.interaction import conversations
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.interaction.conversation import ConversationService
    from backend.app.services.interaction.stream_manager import stream_manager
    from backend.app.services.memory import providers as provider_module
    from backend.app.services.memory.protocol import ContextBlock

    session = indexer_db
    user, conversation = _conversation(session, "hook-user")
    conversation.message_count = 1
    session.commit()

    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    monkeypatch.setattr("backend.app.db.session.SessionLocal", factory)
    monkeypatch.setattr(
        conversations,
        "_get_svc",
        lambda db, _user_id: ConversationService(db),
    )
    monkeypatch.setattr(
        conversations,
        "_build_chat_operational_prompt",
        lambda _content: ("OPERATIONAL RULES", 2),
    )

    class _Provider:
        name = "profile"
        priority = 10

        async def provide(self, _request):
            return ContextBlock(
                provider=self.name,
                title="USER PROFILE",
                text="Name: Hook User",
                tokens=1,
                priority=self.priority,
            )

    monkeypatch.setattr(provider_module, "build_default_providers", lambda _purpose: (_Provider(),))
    monkeypatch.setattr(provider_module, "record_retained_memory_usage", lambda *_args: 0)

    async def _resolve_model_id(_model=None):
        return "test-model"

    async def _resolve_context_window(_model=None, db=None):
        return 32768

    async def _chat_stream(messages, **_kwargs):
        yield {"type": "content", "text": "Answer"}

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "resolve_context_window", _resolve_context_window)
    monkeypatch.setattr(llm_manager, "chat_stream", _chat_stream)
    monkeypatch.setattr(conversations, "schedule_memory_extraction", lambda *_args, **_kwargs: None)

    scheduled: list[tuple[int, int, bool]] = []

    def _schedule(conversation_id: int, user_id: int):
        buffer = stream_manager.get_buffer(conversation_id)
        scheduled.append((conversation_id, user_id, bool(buffer and buffer.done)))
        raise RuntimeError("injected scheduling failure")

    monkeypatch.setattr(conversations, "schedule_conversation_index", _schedule, raising=False)

    try:
        await conversations._generate_response_task_impl(
            conversation.id,
            "Question",
            user_id=user.id,
            model="test-model",
        )
    finally:
        stream_manager._buffers.pop(conversation.id, None)

    assert scheduled == [(conversation.id, user.id, True)]


@pytest.mark.asyncio
async def test_main_backfill_loop_runs_immediately_at_300_second_interval(monkeypatch) -> None:
    from backend.app import main

    calls: list[tuple[str, int]] = []

    class _StopLoop(Exception):
        pass

    async def _run_backfill(*_args, **_kwargs):
        calls.append(("run", 1))
        return []

    async def _sleep(seconds: int):
        calls.append(("sleep", seconds))
        raise _StopLoop

    monkeypatch.setattr(main, "run_conversation_index_backfill", _run_backfill)
    monkeypatch.setattr(main.asyncio, "sleep", _sleep)

    with pytest.raises(_StopLoop):
        await main._conversation_index_backfill_loop()

    assert calls == [("run", 1), ("sleep", 300)]


@pytest.mark.asyncio
async def test_main_shutdown_cancels_and_awaits_background_tasks() -> None:
    from backend.app import main

    started = asyncio.Event()
    finalized = asyncio.Event()

    async def _worker() -> None:
        try:
            started.set()
            await asyncio.Event().wait()
        finally:
            finalized.set()

    task = main._start_background_task(_worker())
    await started.wait()

    await main._cancel_background_tasks()

    assert task.cancelled() is True
    assert finalized.is_set() is True
    assert main._background_tasks == set()
