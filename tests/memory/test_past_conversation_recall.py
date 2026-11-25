"""Tests for cross-chat conversation summary recall."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from qdrant_client import QdrantClient, models
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.core.vector_db import VectorDB
from backend.app.db.base import Base
from backend.app.models.interaction.conversation import Conversation
from backend.app.models.interaction.user import User
from backend.app.models.memory.conversation_summary import ConversationSummary
from backend.app.services.memory.protocol import ContextRequest
from backend.app.services.memory.providers import PastConversationsProvider
from backend.app.services.memory.retrieval import MemoryRetriever


class _Embedder:
    def embed_strict(self, text: str) -> list[float]:
        return [0.1] * 768


class _VectorDB:
    def __init__(self, hits: list[dict] | None = None, fail: bool = False) -> None:
        self.hits = hits or []
        self.fail = fail
        self.calls: list[dict] = []

    def search(self, collection, query, limit=10, filter_payload=None, exclude_payload=None):
        self.calls.append(
            {
                "collection": collection,
                "limit": limit,
                "filter_payload": filter_payload,
                "exclude_payload": exclude_payload,
            }
        )
        if self.fail:
            raise RuntimeError("Qdrant unavailable")
        return self.hits


@pytest.fixture()
def recall_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed(session):
    first_user = User(username="recall-one", full_name="Recall One", hashed_password="hash")
    second_user = User(username="recall-two", full_name="Recall Two", hashed_password="hash")
    session.add_all([first_user, second_user])
    session.flush()
    first_conversation = Conversation(user_id=first_user.id, title="Earlier session")
    current_conversation = Conversation(user_id=first_user.id, title="Current session")
    foreign_conversation = Conversation(user_id=second_user.id, title="Foreign session")
    session.add_all([first_conversation, current_conversation, foreign_conversation])
    session.flush()
    session.add_all(
        [
            ConversationSummary(
                user_id=first_user.id,
                conversation_id=first_conversation.id,
                message_from=1,
                message_to=2,
                title="Vector secret",
                summary="The deployment key is violet-lantern.",
                topics=["deployment"],
            ),
            ConversationSummary(
                user_id=first_user.id,
                conversation_id=current_conversation.id,
                message_from=1,
                message_to=2,
                title="Current",
                summary="Current conversation content.",
                topics=["current"],
            ),
            ConversationSummary(
                user_id=second_user.id,
                conversation_id=foreign_conversation.id,
                message_from=1,
                message_to=2,
                title="Foreign",
                summary="Other user's violet-lantern.",
                topics=["deployment"],
            ),
        ]
    )
    session.commit()
    return first_user, first_conversation, current_conversation


def test_vector_search_preserves_equality_filters_and_adds_exclusion() -> None:
    client = MagicMock()
    client.collection_exists.return_value = True
    client.query_points.return_value = MagicMock(points=[])
    vector_db = VectorDB.__new__(VectorDB)
    vector_db._client = client
    vector_db._available = True

    vector_db.search(
        "cortex_conversations",
        [0.1] * 768,
        limit=3,
        filter_payload={"user_id": 7, "category": "fact"},
        exclude_payload={"conversation_id": 9},
    )

    query_filter = client.query_points.call_args.kwargs["query_filter"]
    assert [(condition.key, condition.match.value) for condition in query_filter.must] == [
        ("user_id", 7),
        ("category", "fact"),
    ]
    assert len(query_filter.must_not) == 1
    exclusion = query_filter.must_not[0]
    assert exclusion.key == "conversation_id"
    assert exclusion.match.value == 9


def test_vector_search_excludes_current_conversation_with_qdrant_local_engine() -> None:
    client = QdrantClient(location=":memory:")
    try:
        client.create_collection(
            collection_name="task7_filter_check",
            vectors_config=models.VectorParams(
                size=2,
                distance=models.Distance.COSINE,
            ),
        )
        client.upsert(
            collection_name="task7_filter_check",
            points=[
                models.PointStruct(
                    id=1,
                    vector=[1.0, 0.0],
                    payload={"user_id": 7, "conversation_id": 9},
                ),
                models.PointStruct(
                    id=2,
                    vector=[1.0, 0.0],
                    payload={"user_id": 7, "conversation_id": 10},
                ),
                models.PointStruct(
                    id=3,
                    vector=[1.0, 0.0],
                    payload={"user_id": 8, "conversation_id": 11},
                ),
            ],
        )
        vector_db = VectorDB.__new__(VectorDB)
        vector_db._client = client
        vector_db._available = True

        hits = vector_db.search(
            "task7_filter_check",
            [1.0, 0.0],
            limit=10,
            filter_payload={"user_id": 7},
            exclude_payload={"conversation_id": 9},
        )

        assert [hit["id"] for hit in hits] == [2]
    finally:
        client.close()


def test_recall_conversations_requires_explicit_current_conversation_id(recall_db) -> None:
    session = recall_db
    user, _earlier, _current = _seed(session)
    vector_db = _VectorDB()
    retriever = MemoryRetriever(
        session,
        embedding_service=_Embedder(),
        vector_db=vector_db,
    )

    with pytest.raises(TypeError):
        retriever.recall_conversations(user.id, "deployment topic")

    results = retriever.recall_conversations(
        user.id,
        "deployment topic",
        current_conversation_id=None,
    )

    assert results == []
    assert vector_db.calls == []


def test_vector_recall_filters_user_and_current_conversation(recall_db) -> None:
    session = recall_db
    user, earlier, current = _seed(session)
    summary_id = session.query(ConversationSummary).filter(ConversationSummary.conversation_id == earlier.id).one().id
    vector_db = _VectorDB(
        [
            {
                "id": "point",
                "score": 0.92,
                "payload": {
                    "user_id": user.id,
                    "conversation_id": earlier.id,
                    "summary_id": summary_id,
                },
            }
        ]
    )
    retriever = MemoryRetriever(
        session,
        embedding_service=_Embedder(),
        vector_db=vector_db,
    )

    results = retriever.recall_conversations(
        user.id,
        "What is the deployment key?",
        current_conversation_id=current.id,
    )

    assert len(results) == 1
    assert results[0].conversation_id == earlier.id
    assert vector_db.calls[0]["filter_payload"] == {"user_id": user.id}
    assert vector_db.calls[0]["exclude_payload"] == {"conversation_id": current.id}


def test_foreign_vector_payload_is_rejected_before_database_reload(recall_db) -> None:
    session = recall_db
    user, earlier, current = _seed(session)
    foreign_summary = session.query(ConversationSummary).filter(ConversationSummary.title == "Foreign").one()
    vector_db = _VectorDB(
        [
            {
                "id": "foreign-point",
                "score": 0.99,
                "payload": {
                    "user_id": foreign_summary.user_id,
                    "conversation_id": foreign_summary.conversation_id,
                    "summary_id": foreign_summary.id,
                },
            }
        ]
    )
    retriever = MemoryRetriever(
        session,
        embedding_service=_Embedder(),
        vector_db=vector_db,
    )

    results = retriever.recall_conversations(
        user.id,
        "deployment topic",
        current_conversation_id=current.id,
    )

    assert [result.conversation_id for result in results] == [earlier.id]
    assert all(result.summary_id != foreign_summary.id for result in results)


def test_database_reload_rejects_foreign_summary_id_from_vector_payload(recall_db) -> None:
    session = recall_db
    user, earlier, current = _seed(session)
    foreign_summary_id = session.query(ConversationSummary).filter(ConversationSummary.title == "Foreign").one().id
    vector_db = _VectorDB(
        [
            {
                "id": "poisoned-point",
                "score": 0.99,
                "payload": {
                    "user_id": user.id,
                    "conversation_id": earlier.id,
                    "summary_id": foreign_summary_id,
                },
            }
        ]
    )
    retriever = MemoryRetriever(
        session,
        embedding_service=_Embedder(),
        vector_db=vector_db,
    )

    results = retriever.recall_conversations(
        user.id,
        "deployment topic",
        current_conversation_id=current.id,
    )

    assert [result.conversation_id for result in results] == [earlier.id]
    assert all(result.summary_id != foreign_summary_id for result in results)


def test_database_reload_rejects_mismatched_conversation_payload(recall_db) -> None:
    session = recall_db
    user, earlier, current = _seed(session)
    summary_id = session.query(ConversationSummary).filter(ConversationSummary.conversation_id == earlier.id).one().id
    unrelated_conversation = Conversation(user_id=user.id, title="Unrelated session")
    session.add(unrelated_conversation)
    session.flush()
    vector_db = _VectorDB(
        [
            {
                "id": "mismatched-point",
                "score": 0.99,
                "payload": {
                    "user_id": user.id,
                    "conversation_id": unrelated_conversation.id,
                    "summary_id": summary_id,
                },
            }
        ]
    )
    retriever = MemoryRetriever(
        session,
        embedding_service=_Embedder(),
        vector_db=vector_db,
    )

    results = retriever.recall_conversations(
        user.id,
        "completely unrelated astronomy question",
        current_conversation_id=current.id,
    )

    assert results == []


def test_current_conversation_vector_hit_does_not_hide_other_session(recall_db) -> None:
    session = recall_db
    user, earlier, current = _seed(session)
    current_summary_id = (
        session.query(ConversationSummary).filter(ConversationSummary.conversation_id == current.id).one().id
    )
    vector_db = _VectorDB(
        [
            {
                "id": "current-point",
                "score": 0.99,
                "payload": {
                    "user_id": user.id,
                    "conversation_id": current.id,
                    "summary_id": current_summary_id,
                },
            }
        ]
    )
    retriever = MemoryRetriever(
        session,
        embedding_service=_Embedder(),
        vector_db=vector_db,
    )

    results = retriever.recall_conversations(
        user.id,
        "deployment topic",
        current_conversation_id=current.id,
    )

    assert [result.conversation_id for result in results] == [earlier.id]


def test_zero_score_vector_hit_is_not_claimed_as_a_match(recall_db) -> None:
    session = recall_db
    user, earlier, current = _seed(session)
    summary_id = session.query(ConversationSummary).filter(ConversationSummary.conversation_id == earlier.id).one().id
    vector_db = _VectorDB(
        [
            {
                "id": "zero-score-point",
                "score": 0.0,
                "payload": {
                    "user_id": user.id,
                    "conversation_id": earlier.id,
                    "summary_id": summary_id,
                },
            }
        ]
    )
    retriever = MemoryRetriever(
        session,
        embedding_service=_Embedder(),
        vector_db=vector_db,
    )

    results = retriever.recall_conversations(
        user.id,
        "completely unrelated astronomy question",
        current_conversation_id=current.id,
    )

    assert results == []


@pytest.mark.parametrize("query", ["", "what is this"])
def test_empty_or_stop_word_only_query_skips_vector_calls(recall_db, query: str) -> None:
    session = recall_db
    user, earlier, current = _seed(session)
    summary_id = session.query(ConversationSummary).filter(ConversationSummary.conversation_id == earlier.id).one().id
    vector_db = _VectorDB(
        [
            {
                "id": "irrelevant-point",
                "score": 0.99,
                "payload": {
                    "user_id": user.id,
                    "conversation_id": earlier.id,
                    "summary_id": summary_id,
                },
            }
        ]
    )
    embed_calls = 0

    class _TrackingEmbedder:
        def embed_strict(self, text: str) -> list[float]:
            nonlocal embed_calls
            embed_calls += 1
            return [0.1] * 768

    retriever = MemoryRetriever(
        session,
        embedding_service=_TrackingEmbedder(),
        vector_db=vector_db,
    )

    results = retriever.recall_conversations(
        user.id,
        query,
        current_conversation_id=current.id,
    )

    assert results == []
    assert embed_calls == 0
    assert vector_db.calls == []


def test_missing_qdrant_falls_back_to_user_scoped_keyword(recall_db) -> None:
    session = recall_db
    user, earlier, current = _seed(session)
    retriever = MemoryRetriever(
        session,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(fail=True),
    )

    results = retriever.recall_conversations(
        user.id,
        "violet-lantern",
        current_conversation_id=current.id,
    )

    assert len(results) == 1
    assert results[0].conversation_id == earlier.id
    assert results[0].score > 0


def test_conversation_recall_returns_at_most_top_three(recall_db) -> None:
    session = recall_db
    user, _earlier, current = _seed(session)
    for index in range(4):
        conversation = Conversation(
            user_id=user.id,
            title=f"Earlier deployment session {index}",
        )
        session.add(conversation)
        session.flush()
        session.add(
            ConversationSummary(
                user_id=user.id,
                conversation_id=conversation.id,
                message_from=1,
                message_to=2,
                title=f"Deployment summary {index}",
                summary="Shared deployment topic.",
                topics=["deployment"],
            )
        )
    session.commit()
    retriever = MemoryRetriever(
        session,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(fail=True),
    )

    results = retriever.recall_conversations(
        user.id,
        "deployment topic",
        current_conversation_id=current.id,
        limit=10,
    )

    assert len(results) == 3
    assert all(result.score > 0 for result in results)


def test_keyword_fallback_scores_conversation_title(recall_db) -> None:
    session = recall_db
    user, earlier, current = _seed(session)
    earlier.title = "Vector DB migration"
    summary = session.query(ConversationSummary).filter(ConversationSummary.conversation_id == earlier.id).one()
    summary.title = "Deployment notes"
    summary.summary = "We selected the persistence layer."
    session.commit()
    retriever = MemoryRetriever(
        session,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(fail=True),
    )

    results = retriever.recall_conversations(
        user.id,
        "Vector DB migration",
        current_conversation_id=current.id,
    )

    assert [result.conversation_id for result in results] == [earlier.id]
    assert results[0].score > 0


def test_keyword_fallback_omits_zero_overlap_summaries(recall_db) -> None:
    session = recall_db
    user, _earlier, current = _seed(session)
    retriever = MemoryRetriever(
        session,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(fail=True),
    )

    results = retriever.recall_conversations(
        user.id,
        "completely unrelated astronomy question",
        current_conversation_id=current.id,
    )

    assert results == []


def test_ollama_embedding_failure_falls_back_to_user_scoped_keyword(recall_db) -> None:
    session = recall_db
    user, earlier, current = _seed(session)

    class _FailingEmbedder:
        def embed_strict(self, text: str) -> list[float]:
            raise RuntimeError("Ollama embedding service unavailable")

    vector_db = _VectorDB()
    retriever = MemoryRetriever(
        session,
        embedding_service=_FailingEmbedder(),
        vector_db=vector_db,
    )

    results = retriever.recall_conversations(
        user.id,
        "violet-lantern",
        current_conversation_id=current.id,
    )

    assert [result.conversation_id for result in results] == [earlier.id]
    assert vector_db.calls == []


@pytest.mark.asyncio
async def test_provider_caps_rendered_conversations_at_three() -> None:
    class _Retriever:
        def recall_conversations(self, *args, **kwargs):
            return [
                SimpleNamespace(
                    summary_id=index,
                    conversation_id=index + 100,
                    title=f"Earlier session {index}",
                    summary=f"Earlier summary {index}",
                    created_at=datetime(2026, 11, 8, 15, 30, tzinfo=timezone.utc),
                    score=0.9,
                )
                for index in range(5)
            ]

    request = ContextRequest(
        session_factory=MagicMock,
        user_id=7,
        user_message="What did we decide?",
        conversation_id=42,
    )

    block = await PastConversationsProvider(retriever_factory=lambda _session: _Retriever()).provide(request)

    assert block is not None
    assert len(block.items) == 3
    assert [item["summary_id"] for item in block.items] == [0, 1, 2]


@pytest.mark.asyncio
async def test_provider_omits_block_without_current_conversation_id() -> None:
    calls = 0

    class _Retriever:
        def recall_conversations(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            return []

    request = ContextRequest(
        session_factory=MagicMock,
        user_id=7,
        user_message="What did we decide?",
    )

    block = await PastConversationsProvider(retriever_factory=lambda _session: _Retriever()).provide(request)

    assert block is None
    assert calls == 0


@pytest.mark.asyncio
async def test_provider_degrades_to_none_when_retrieval_fails() -> None:
    class _FailingRetriever:
        def recall_conversations(self, *args, **kwargs):
            raise RuntimeError("Qdrant and Ollama unavailable")

    request = ContextRequest(
        session_factory=MagicMock,
        user_id=7,
        user_message="What did we decide?",
        conversation_id=42,
    )

    block = await PastConversationsProvider(retriever_factory=lambda _session: _FailingRetriever()).provide(request)

    assert block is None


@pytest.mark.asyncio
async def test_provider_renders_earlier_session_and_citation_metadata() -> None:
    captured: dict[str, object] = {}

    class _Retriever:
        def recall_conversations(
            self,
            user_id: int,
            query: str,
            current_conversation_id: int,
            limit: int = 3,
        ):
            captured.update(
                user_id=user_id,
                query=query,
                current_conversation_id=current_conversation_id,
                limit=limit,
            )
            return [
                SimpleNamespace(
                    summary_id=11,
                    conversation_id=22,
                    title="Vector DB migration",
                    summary="Chose Qdrant with user-scoped collections.",
                    created_at=datetime(2026, 11, 8, 15, 30, tzinfo=timezone.utc),
                    score=0.87,
                )
            ]

    request = ContextRequest(
        session_factory=MagicMock,
        user_id=7,
        user_message="What did we decide about the vector database?",
        conversation_id=42,
    )

    block = await PastConversationsProvider(retriever_factory=lambda _session: _Retriever()).provide(request)

    assert block is not None
    assert block.provider == "past_conversations"
    assert block.title == "PAST CONVERSATIONS (earlier sessions)"
    assert "Vector DB migration" in block.text
    assert "2026-11-08T15:30:00+00:00" in block.text
    assert "Chose Qdrant with user-scoped collections." in block.text
    assert block.items == [
        {
            "summary_id": 11,
            "conversation_id": 22,
            "date": "2026-11-08T15:30:00+00:00",
            "title": "Vector DB migration",
            "score": 0.87,
            "text": "Vector DB migration (2026-11-08T15:30:00+00:00): Chose Qdrant with user-scoped collections.",
        }
    ]
    assert captured == {
        "user_id": 7,
        "query": "What did we decide about the vector database?",
        "current_conversation_id": 42,
        "limit": 3,
    }


def test_foreign_and_current_summaries_are_excluded(recall_db) -> None:
    session = recall_db
    user, earlier, current = _seed(session)
    foreign_conversation = session.query(Conversation).filter(Conversation.title == "Foreign session").one()
    foreign_summary = session.query(ConversationSummary).filter(ConversationSummary.title == "Foreign").one()
    retriever = MemoryRetriever(
        session,
        embedding_service=_Embedder(),
        vector_db=_VectorDB(fail=True),
    )

    results = retriever.recall_conversations(
        user.id,
        "conversation content deployment",
        current_conversation_id=current.id,
    )

    assert [(result.conversation_id, result.title) for result in results] == [(earlier.id, earlier.title)]
    assert foreign_conversation.id not in {result.conversation_id for result in results}
    assert foreign_conversation.title not in {result.title for result in results}
    assert foreign_summary.title not in {result.title for result in results}
