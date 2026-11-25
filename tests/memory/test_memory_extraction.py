"""Behavior tests for background memory extraction."""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import datetime, timezone

import pytest

from backend.app.models.interaction.conversation import Conversation, ConversationMessage
from backend.app.models.interaction.user import User
from backend.app.models.memory.long_term_memory import LongTermMemory


class _EmbeddingService:
    def __init__(self) -> None:
        self.embed_thread_ids: list[int] = []

    def embed_strict(self, _text: str) -> list[float]:
        self.embed_thread_ids.append(threading.get_ident())
        return [0.1] * 768


class _FailingEmbeddingService:
    def embed_strict(self, _text: str) -> list[float]:
        raise RuntimeError("embedding provider unavailable")


class _VectorDB:
    def __init__(self, hits: list[dict] | None = None) -> None:
        self.hits = hits or []
        self.upserts: list[tuple[str, list[dict]]] = []
        self.searches: list[tuple[str, dict]] = []
        self.search_thread_ids: list[int] = []
        self.upsert_thread_ids: list[int] = []

    def search(self, collection: str, *_args, **kwargs) -> list[dict]:
        self.search_thread_ids.append(threading.get_ident())
        self.searches.append((collection, kwargs))
        return list(self.hits)

    def upsert(self, collection: str, points: list[dict]) -> bool:
        self.upsert_thread_ids.append(threading.get_ident())
        self.upserts.append((collection, points))
        return True


def _create_conversation(db, user_id: int, messages: list[tuple[str, str]]) -> Conversation:
    conversation = Conversation(user_id=user_id, title="Extraction test")
    db.add(conversation)
    db.flush()
    for role, content in messages:
        db.add(
            ConversationMessage(
                conversation_id=conversation.id,
                role=role,
                content=content,
                tokens=0,
            )
        )
    db.commit()
    return conversation


@pytest.mark.asyncio
async def test_extraction_uses_newest_fifty_messages_without_unrelated_memory(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-window", full_name="Window User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            (role, f"message-{index} {'user statement' if role == 'user' else 'assistant reply'}")
            for index in range(60)
            for role in ("user", "assistant")
        ],
    )
    db_session.add(
        LongTermMemory(
            user_id=user.id,
            category="fact",
            title="Private memory",
            content="UNRELATED_MEMORY_SENTINEL",
            confidence=0.9,
            source="conversation",
            source_id=999,
            tags=[],
            is_active=True,
        )
    )
    db_session.commit()

    captured: dict[str, object] = {}

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(messages, **_kwargs):
        captured["messages"] = messages
        captured["model"] = _kwargs.get("model")
        return LLMResponse(content=json.dumps([]), model="concrete-model")

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    prompt = "\n".join(message.content for message in captured["messages"])
    assert "message-59" in prompt
    assert "message-0" not in prompt
    assert "UNRELATED_MEMORY_SENTINEL" not in prompt
    assert captured["model"] == "concrete-model"


@pytest.mark.asyncio
async def test_extraction_cannot_read_another_users_conversation(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.memory.extraction import MemoryExtractionService

    owner = User(username="extract-owner", full_name="Owner User", hashed_password="hash")
    other = User(username="extract-other", full_name="Other User", hashed_password="hash")
    db_session.add_all([owner, other])
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        owner.id,
        [("user", "I use PostgreSQL in production.")],
    )

    async def _resolve_model_id(_model=None):
        raise AssertionError("LLM must not run for a conversation owned by another user")

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)

    stored = await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, other.id)

    assert stored == []
    assert db_session.query(LongTermMemory).filter(LongTermMemory.user_id == other.id).count() == 0


@pytest.mark.asyncio
async def test_extraction_prompt_declares_strict_raw_json_record_contract(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-contract", full_name="Contract User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I use PostgreSQL in production."),
            ("assistant", "Noted."),
        ],
    )
    captured: dict[str, object] = {}

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(messages, **_kwargs):
        captured["messages"] = messages
        return LLMResponse(content="[]", model="concrete-model")

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    system_prompt = captured["messages"][0].content
    for field in ("category", "kind", "title", "content", "confidence"):
        assert field in system_prompt
    for category in ("preference", "pattern", "correction", "fact", "context", "personality"):
        assert category in system_prompt
    for kind in ("style", "expertise", "project", "topic", "constraint", "fact", "event"):
        assert kind in system_prompt
    assert "raw JSON array" in system_prompt
    assert "preference: style, expertise, project, topic, constraint" in system_prompt
    assert "fact: fact, event" in system_prompt
    assert "correction: fact" in system_prompt
    assert "pattern: fact" in system_prompt
    assert "personality: fact" in system_prompt
    assert "context: fact, event" in system_prompt
    assert "Facts describe stable" in system_prompt
    assert "Preferences describe" in system_prompt
    assert "Events describe" in system_prompt
    assert "existing memories" not in system_prompt.casefold()


@pytest.mark.asyncio
async def test_invalid_contract_records_are_rejected_without_blocking_valid_record(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-invalid", full_name="Invalid User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I use PostgreSQL for production data."),
            ("assistant", "Noted."),
        ],
    )

    base_record = {
        "category": "fact",
        "kind": "fact",
        "title": "Production database",
        "content": "The user uses PostgreSQL for production data.",
        "confidence": 0.8,
    }
    invalid_records = [
        {**base_record, "category": "unknown"},
        {**base_record, "kind": "unknown"},
        {**base_record, "confidence": 1.1},
        {**base_record, "title": "x" * 51},
        {**base_record, "content": "x" * 201},
        {**base_record, "unexpected": "field"},
        {**base_record, "confidence": "0.8"},
    ]

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps([*invalid_records, base_record]),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    memories = db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).all()
    assert len(memories) == 1
    assert memories[0].content == base_record["content"]
    assert memories[0].confidence == pytest.approx(0.8)
    assert memories[0].access_count == 0


@pytest.mark.asyncio
async def test_fenced_json_is_rejected_as_strict_raw_array(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-fenced", full_name="Fenced User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "The project ships on Friday."),
            ("assistant", "Noted."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=(
                "```json\n"
                '[{"category":"fact","kind":"fact","title":"Ship date",'
                '"content":"The project ships on Friday.","confidence":0.8}]\n'
                "```"
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    stored = await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    assert stored == []
    assert db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).count() == 0


@pytest.mark.asyncio
async def test_non_array_json_contract_uses_heuristic_fallback(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-non-array", full_name="Contract User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I'm a backend engineer."),
            ("assistant", "Noted."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(content="{}", model="concrete-model")

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    memories = db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).all()
    assert len(memories) == 1
    assert memories[0].category == "fact"
    assert "backend engineer" in memories[0].content


@pytest.mark.asyncio
async def test_valid_fact_creates_long_term_memory_with_conversation_provenance(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-fact", full_name="Fact User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I use PostgreSQL for production data."),
            ("assistant", "Noted."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "fact",
                        "kind": "fact",
                        "title": "Production database",
                        "content": "The user uses PostgreSQL for production data.",
                        "confidence": 0.8,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    stored = await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    memories = db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).all()
    assert len(stored) == 1
    assert len(memories) == 1
    memory = memories[0]
    assert memory.category == "fact"
    assert memory.title == "Production database"
    assert memory.content == "The user uses PostgreSQL for production data."
    assert memory.confidence == pytest.approx(0.8)
    assert memory.source == "conversation"
    assert memory.source_id == conversation.id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("category", "kind", "expected_store"),
    [
        ("preference", "style", "preference"),
        ("preference", "expertise", "preference"),
        ("preference", "project", "preference"),
        ("preference", "topic", "preference"),
        ("preference", "constraint", "preference"),
        ("fact", "fact", "long_term"),
        ("fact", "event", "episodic"),
        ("correction", "fact", "long_term"),
        ("pattern", "fact", "long_term"),
        ("personality", "fact", "long_term"),
        ("context", "fact", "long_term"),
        ("context", "event", "episodic"),
    ],
)
async def test_every_advertised_category_kind_pair_is_persisted(
    db_session,
    monkeypatch,
    category: str,
    kind: str,
    expected_store: str,
) -> None:
    from backend.app.models.memory.episodic import EpisodicMemory
    from backend.app.models.memory.user_preference import UserPreference
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(
        username=f"extract-{category}-{kind}",
        full_name="Pair User",
        hashed_password="hash",
    )
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I use PostgreSQL for production data."),
            ("assistant", "Noted."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": category,
                        "kind": kind,
                        "title": "Extracted memory",
                        "content": "The user uses PostgreSQL for production data.",
                        "confidence": 0.8,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    counts = {
        "long_term": db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).count(),
        "preference": db_session.query(UserPreference).filter(UserPreference.user_id == user.id).count(),
        "episodic": db_session.query(EpisodicMemory).filter(EpisodicMemory.user_id == user.id).count(),
    }
    assert counts[expected_store] == 1
    assert sum(counts.values()) == 1


@pytest.mark.asyncio
async def test_mismatched_category_kind_pair_is_coerced(
    db_session,
    monkeypatch,
    caplog,
) -> None:
    from backend.app.models.memory.user_preference import UserPreference
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-invalid-pair", full_name="Pair User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I use PostgreSQL for production data."),
            ("assistant", "Noted."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "fact",
                        "kind": "style",
                        "title": "Invalid pair",
                        "content": "The user uses PostgreSQL for production data.",
                        "confidence": 0.8,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)
    caplog.set_level("INFO", logger="backend.app.services.memory.extraction")

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    # A topical kind under a non-preference category is coerced, not dropped:
    # the statement is durable, so the category is corrected instead.
    assert "Coerced memory extraction pair" in caplog.text
    assert db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).count() == 0
    assert db_session.query(UserPreference).filter(UserPreference.user_id == user.id).count() == 1


@pytest.mark.asyncio
async def test_new_long_term_memory_is_embedded_and_upserted(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService
    from backend.app.services.memory.retrieval import MEMORY_COLLECTION, memory_point_id

    user = User(username="extract-embedding", full_name="Embedding User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I use PostgreSQL for production data."),
            ("assistant", "Noted."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "fact",
                        "kind": "fact",
                        "title": "Production database",
                        "content": "The user uses PostgreSQL for production data.",
                        "confidence": 0.8,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)
    vector_db = _VectorDB()

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=vector_db,
    ).extract(conversation.id, user.id)

    memories = db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).all()
    assert len(memories) == 1
    memory = memories[0]
    assert len(vector_db.upserts) == 1
    collection, points = vector_db.upserts[0]
    assert collection == MEMORY_COLLECTION
    assert len(points) == 1
    point = points[0]
    assert point["id"] == memory_point_id(memory.id)
    assert point["payload"]["user_id"] == user.id
    assert point["payload"]["memory_id"] == memory.id
    assert memory.embedding_id == str(memory_point_id(memory.id))


@pytest.mark.asyncio
async def test_embedding_and_vector_io_run_off_event_loop_thread(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-threading", full_name="Threading User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I use PostgreSQL for production data."),
            ("assistant", "Noted."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "fact",
                        "kind": "fact",
                        "title": "Production database",
                        "content": "The user uses PostgreSQL for production data.",
                        "confidence": 0.8,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)
    vector_db = _VectorDB()
    embedding_service = _EmbeddingService()

    await MemoryExtractionService(
        db_session,
        embedding_service=embedding_service,
        vector_db=vector_db,
    ).extract(conversation.id, user.id)

    event_loop_thread_id = threading.get_ident()
    assert embedding_service.embed_thread_ids
    assert all(thread_id != event_loop_thread_id for thread_id in embedding_service.embed_thread_ids)
    assert vector_db.search_thread_ids
    assert vector_db.upsert_thread_ids
    assert all(thread_id != event_loop_thread_id for thread_id in vector_db.search_thread_ids)
    assert all(thread_id != event_loop_thread_id for thread_id in vector_db.upsert_thread_ids)


@pytest.mark.asyncio
async def test_vector_failure_does_not_block_long_term_memory_persistence(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-vector-failure", full_name="Vector User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I use PostgreSQL for production data."),
            ("assistant", "Noted."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "fact",
                        "kind": "fact",
                        "title": "Production database",
                        "content": "The user uses PostgreSQL for production data.",
                        "confidence": 0.8,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    await MemoryExtractionService(
        db_session,
        embedding_service=_FailingEmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    memories = db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).all()
    assert len(memories) == 1
    assert memories[0].content == "The user uses PostgreSQL for production data."
    assert memories[0].embedding_id is None


@pytest.mark.asyncio
async def test_preference_creates_typed_user_preference_with_conversation_provenance(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.models.memory.user_preference import UserPreference
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-preference", full_name="Preference User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I prefer table responses when comparing databases."),
            ("assistant", "Understood."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "preference",
                        "kind": "style",
                        "title": "Response format",
                        "content": "The user prefers table responses when comparing databases.",
                        "confidence": 0.75,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)
    vector_db = _VectorDB()

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=vector_db,
    ).extract(conversation.id, user.id)

    preferences = db_session.query(UserPreference).filter(UserPreference.user_id == user.id).all()
    assert len(preferences) == 1
    preference = preferences[0]
    assert preference.kind == "style"
    assert preference.key == "response_format"
    assert preference.value == "The user prefers table responses when comparing databases."
    assert preference.confidence == pytest.approx(0.75)
    assert preference.source == "conversation"
    assert preference.source_id == conversation.id
    assert vector_db.searches[0][0] == "cortex_preferences"
    assert vector_db.upserts[0][0] == "cortex_preferences"
    assert vector_db.upserts[0][1][0]["payload"]["preference_id"] == preference.id


@pytest.mark.asyncio
async def test_preference_key_is_truncated_to_schema_limit(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.models.memory.user_preference import UserPreference
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-long-key", full_name="Preference User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    repeated = "alpha beta " * 12
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", repeated.strip()),
            ("assistant", "Noted."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "preference",
                        "kind": "style",
                        "title": "---",
                        "content": repeated.strip(),
                        "confidence": 0.8,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    preferences = db_session.query(UserPreference).filter(UserPreference.user_id == user.id).all()
    assert len(preferences) == 1
    assert 1 <= len(preferences[0].key) <= 128


@pytest.mark.asyncio
async def test_one_record_persistence_failure_does_not_abort_remaining_records(
    db_session,
    monkeypatch,
    caplog,
) -> None:
    from backend.app.models.memory.user_preference import UserPreference
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService
    from backend.app.services.memory.preferences import PreferenceService

    user = User(username="extract-record-failure", full_name="Failure User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            (
                "user",
                "I prefer dark mode and I work with Rust every day.",
            ),
            ("assistant", "Noted."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "preference",
                        "kind": "style",
                        "title": "Broken",
                        "content": "The user prefers dark mode.",
                        "confidence": 0.8,
                    },
                    {
                        "category": "preference",
                        "kind": "expertise",
                        "title": "Rust expertise",
                        "content": "The user works with Rust every day.",
                        "confidence": 0.8,
                    },
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)
    original_upsert = PreferenceService.upsert

    def _fail_one_upsert(self, user_id, data):
        if data.key == "broken":
            raise ValueError("injected preference persistence failure")
        return original_upsert(self, user_id, data)

    monkeypatch.setattr(PreferenceService, "upsert", _fail_one_upsert)
    caplog.set_level("ERROR", logger="backend.app.services.memory.extraction")

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    preferences = db_session.query(UserPreference).filter(UserPreference.user_id == user.id).all()
    assert len(preferences) == 1
    assert preferences[0].kind == "expertise"
    assert "Failed to persist memory extraction record" in caplog.text


@pytest.mark.asyncio
async def test_normalized_preference_content_reinforces_existing_preference(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.models.memory.user_preference import UserPreference
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-pref-duplicate", full_name="Preference User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I prefer table responses when comparing databases."),
            ("assistant", "Understood."),
        ],
    )
    existing = UserPreference(
        user_id=user.id,
        kind="style",
        key="legacy_table_response",
        value="THE USER PREFERS TABLE RESPONSES WHEN COMPARING DATABASES!",
        confidence=0.5,
        source="conversation",
        source_id=99,
        last_seen_at=datetime.now(timezone.utc),
        is_active=True,
    )
    db_session.add(existing)
    db_session.commit()
    existing_id = existing.id

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "preference",
                        "kind": "style",
                        "title": "Response format",
                        "content": "The user prefers table responses when comparing databases.",
                        "confidence": 0.8,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    preferences = db_session.query(UserPreference).filter(UserPreference.user_id == user.id).all()
    assert len(preferences) == 1
    db_session.refresh(existing)
    assert existing.id == existing_id
    assert existing.key == "legacy_table_response"
    assert existing.confidence == pytest.approx(0.65)
    assert existing.source == "conversation"
    assert existing.source_id == conversation.id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("score", "expected_count", "expected_confidence"),
    [
        (0.86, 1, 0.65),
        (0.85, 2, 0.5),
    ],
)
async def test_preference_vector_similarity_uses_strict_threshold(
    db_session,
    monkeypatch,
    score: float,
    expected_count: int,
    expected_confidence: float,
) -> None:
    from backend.app.models.memory.user_preference import UserPreference
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-pref-vector", full_name="Preference User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I prefer table responses when comparing databases."),
            ("assistant", "Understood."),
        ],
    )
    existing = UserPreference(
        user_id=user.id,
        kind="style",
        key="legacy_response_format",
        value="The user wants tabular responses when comparing databases.",
        confidence=0.5,
        source="conversation",
        source_id=99,
        last_seen_at=datetime.now(timezone.utc),
        is_active=True,
    )
    db_session.add(existing)
    db_session.commit()
    existing_id = existing.id

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "preference",
                        "kind": "style",
                        "title": "Response format",
                        "content": "The user prefers table responses when comparing databases.",
                        "confidence": 0.8,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)
    vector_db = _VectorDB(
        [
            {
                "id": "preference-hit",
                "score": score,
                "payload": {
                    "user_id": user.id,
                    "entity_type": "preference",
                    "preference_id": existing_id,
                },
            }
        ]
    )

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=vector_db,
    ).extract(conversation.id, user.id)

    preferences = db_session.query(UserPreference).filter(UserPreference.user_id == user.id).all()
    assert len(preferences) == expected_count
    db_session.refresh(existing)
    assert existing.confidence == pytest.approx(expected_confidence)


@pytest.mark.asyncio
async def test_event_creates_episodic_memory_with_conversation_provenance(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.models.memory.episodic import EpisodicMemory
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-event", full_name="Event User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "We decided to use PostgreSQL for the new service."),
            ("assistant", "Decision recorded."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "fact",
                        "kind": "event",
                        "title": "Database decision",
                        "content": "The team decided to use PostgreSQL for the new service.",
                        "confidence": 0.9,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)
    vector_db = _VectorDB()

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=vector_db,
    ).extract(conversation.id, user.id)

    memories = db_session.query(EpisodicMemory).filter(EpisodicMemory.user_id == user.id).all()
    assert len(memories) == 1
    memory = memories[0]
    assert memory.content == "The team decided to use PostgreSQL for the new service."
    assert memory.confidence == pytest.approx(0.9)
    assert memory.context["source"] == "conversation"
    assert memory.context["source_id"] == conversation.id
    assert memory.context["title"] == "Database decision"
    assert vector_db.searches[0][0] == "cortex_events"
    assert vector_db.upserts[0][0] == "cortex_events"
    assert vector_db.upserts[0][1][0]["payload"]["event_id"] == memory.id


@pytest.mark.asyncio
async def test_normalized_event_content_reinforces_existing_episodic_memory(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.models.memory.episodic import EpisodicMemory
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-event-duplicate", full_name="Event User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "We decided to use PostgreSQL for the new service."),
            ("assistant", "Decision recorded."),
        ],
    )
    existing = EpisodicMemory(
        user_id=user.id,
        content="THE TEAM DECIDED TO USE POSTGRESQL FOR THE NEW SERVICE!",
        context={"source": "conversation", "source_id": 99},
        importance=0.5,
        confidence=0.5,
        access_count=0,
        recency_score=1.0,
    )
    db_session.add(existing)
    db_session.commit()

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "fact",
                        "kind": "event",
                        "title": "Database decision",
                        "content": "The team decided to use PostgreSQL for the new service.",
                        "confidence": 0.9,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    memories = db_session.query(EpisodicMemory).filter(EpisodicMemory.user_id == user.id).all()
    assert len(memories) == 1
    db_session.refresh(existing)
    assert existing.confidence == pytest.approx(0.65)
    assert existing.access_count == 1
    assert existing.context["source"] == "conversation"
    assert existing.context["source_id"] == conversation.id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("score", "expected_count", "expected_confidence"),
    [
        (0.86, 1, 0.65),
        (0.85, 2, 0.5),
    ],
)
async def test_event_vector_similarity_uses_strict_threshold(
    db_session,
    monkeypatch,
    score: float,
    expected_count: int,
    expected_confidence: float,
) -> None:
    from backend.app.models.memory.episodic import EpisodicMemory
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-event-vector", full_name="Event User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "We decided to use PostgreSQL for the new service."),
            ("assistant", "Decision recorded."),
        ],
    )
    existing = EpisodicMemory(
        user_id=user.id,
        content="The team selected PostgreSQL for the new service.",
        context={"source": "conversation", "source_id": 99},
        importance=0.5,
        confidence=0.5,
        access_count=0,
        recency_score=1.0,
    )
    db_session.add(existing)
    db_session.commit()
    existing_id = existing.id

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "fact",
                        "kind": "event",
                        "title": "Database decision",
                        "content": "The team decided to use PostgreSQL for the new service.",
                        "confidence": 0.9,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)
    vector_db = _VectorDB(
        [
            {
                "id": "event-hit",
                "score": score,
                "payload": {
                    "user_id": user.id,
                    "entity_type": "event",
                    "event_id": existing_id,
                },
            }
        ]
    )

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=vector_db,
    ).extract(conversation.id, user.id)

    memories = db_session.query(EpisodicMemory).filter(EpisodicMemory.user_id == user.id).all()
    assert len(memories) == expected_count
    db_session.refresh(existing)
    assert existing.confidence == pytest.approx(expected_confidence)


@pytest.mark.asyncio
async def test_ungrounded_llm_output_is_rejected(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-grounding", full_name="Grounding User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "My favorite color is blue."),
            ("assistant", "Good to know."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "fact",
                        "kind": "fact",
                        "title": "Deployment target",
                        "content": "The team deploys Kubernetes to production.",
                        "confidence": 0.9,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    stored = await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    assert stored == []
    assert db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).count() == 0


@pytest.mark.asyncio
async def test_duplicate_fact_reinforces_existing_memory_instead_of_creating_another(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-duplicate", full_name="Duplicate User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I use PostgreSQL for production data."),
            ("assistant", "Noted."),
        ],
    )
    existing = LongTermMemory(
        user_id=user.id,
        category="fact",
        title="Production database",
        content="the user uses postgresql for production data!",
        confidence=0.5,
        source="conversation",
        source_id=123,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add(existing)
    db_session.commit()

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "fact",
                        "kind": "fact",
                        "title": "Production database",
                        "content": "The user uses PostgreSQL for production data.",
                        "confidence": 0.8,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    memories = db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).all()
    assert len(memories) == 1
    db_session.refresh(existing)
    assert existing.confidence == pytest.approx(0.65)
    assert existing.access_count == 1
    assert existing.source_id == conversation.id


@pytest.mark.asyncio
async def test_vector_similarity_above_threshold_reinforces_existing_fact(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-vector-duplicate", full_name="Vector User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I use PostgreSQL for production data."),
            ("assistant", "Noted."),
        ],
    )
    existing = LongTermMemory(
        user_id=user.id,
        category="fact",
        title="Database stack",
        content="Production workloads run on PostgreSQL.",
        confidence=0.5,
        source="conversation",
        source_id=123,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add(existing)
    db_session.commit()
    existing_id = existing.id

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "fact",
                        "kind": "fact",
                        "title": "Production database",
                        "content": "The user uses PostgreSQL for production data.",
                        "confidence": 0.8,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)
    vector_db = _VectorDB(
        [
            {
                "id": "vector-hit",
                "score": 0.93,
                "payload": {"user_id": user.id, "memory_id": existing_id},
            }
        ]
    )

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=vector_db,
    ).extract(conversation.id, user.id)

    memories = db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).all()
    assert len(memories) == 1
    db_session.refresh(existing)
    assert existing.confidence == pytest.approx(0.65)
    assert existing.access_count == 1


@pytest.mark.asyncio
async def test_vector_similarity_at_threshold_is_not_duplicate(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMResponse
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-vector-threshold", full_name="Vector User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I use PostgreSQL for production data."),
            ("assistant", "Noted."),
        ],
    )
    existing = LongTermMemory(
        user_id=user.id,
        category="fact",
        title="Database stack",
        content="Production workloads run on PostgreSQL.",
        confidence=0.5,
        source="conversation",
        source_id=123,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add(existing)
    db_session.commit()
    existing_id = existing.id

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        return LLMResponse(
            content=json.dumps(
                [
                    {
                        "category": "fact",
                        "kind": "fact",
                        "title": "Production database",
                        "content": "The user uses PostgreSQL for production data.",
                        "confidence": 0.8,
                    }
                ]
            ),
            model="concrete-model",
        )

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)
    vector_db = _VectorDB(
        [
            {
                "id": "vector-hit",
                "score": 0.85,
                "payload": {"user_id": user.id, "memory_id": existing_id},
            }
        ]
    )

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=vector_db,
    ).extract(conversation.id, user.id)

    memories = db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).all()
    assert len(memories) == 2
    db_session.refresh(existing)
    assert existing.confidence == pytest.approx(0.5)
    assert existing.access_count == 0


@pytest.mark.asyncio
async def test_llm_failure_falls_back_to_heuristic_fact_and_preference_extraction(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.models.memory.user_preference import UserPreference
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-fallback", full_name="Fallback User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I'm a backend engineer and I prefer concise explanations."),
            ("assistant", "Understood."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        raise RuntimeError("extraction provider unavailable")

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)
    vector_db = _VectorDB()

    stored = await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=vector_db,
    ).extract(conversation.id, user.id)

    memories = db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).all()
    preferences = db_session.query(UserPreference).filter(UserPreference.user_id == user.id).all()
    assert stored
    assert len(memories) == 1
    assert memories[0].category == "fact"
    assert "backend engineer" in memories[0].content
    assert len(preferences) == 1
    assert preferences[0].kind == "style"
    assert preferences[0].key == "preferred_concise_explanations"
    assert {collection for collection, _points in vector_db.upserts} == {
        "cortex_memories",
        "cortex_preferences",
    }


@pytest.mark.asyncio
async def test_repeated_fallback_does_not_append_duplicate_conversation_summary(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-summary-guard", full_name="Summary User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I use PostgreSQL in production."),
            ("assistant", "Noted."),
            ("user", "I prefer concise explanations."),
            ("assistant", "Understood."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        raise RuntimeError("extraction provider unavailable")

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)
    service = MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    )

    await service.extract(conversation.id, user.id)
    db_session.add(
        ConversationMessage(
            conversation_id=conversation.id,
            role="user",
            content="I also want detailed architecture notes.",
            tokens=0,
        )
    )
    db_session.add(
        ConversationMessage(
            conversation_id=conversation.id,
            role="assistant",
            content="Understood.",
            tokens=0,
        )
    )
    db_session.commit()
    await service.extract(conversation.id, user.id)

    summaries = (
        db_session.query(LongTermMemory)
        .filter(
            LongTermMemory.user_id == user.id,
            LongTermMemory.source == "conversation",
            LongTermMemory.source_id == conversation.id,
            LongTermMemory.title.like("conversation about:%"),
        )
        .all()
    )
    assert len(summaries) == 1


@pytest.mark.asyncio
async def test_model_resolution_failure_uses_heuristic_fallback(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.models.memory.user_preference import UserPreference
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-model-resolution", full_name="Model User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            ("user", "I'm a backend engineer and I prefer concise explanations."),
            ("assistant", "Understood."),
        ],
    )

    async def _resolve_model_id(_model=None):
        raise RuntimeError("model catalog unavailable")

    async def _chat(*_args, **_kwargs):
        raise AssertionError("LLM must not run when model resolution fails")

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    memories = db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).all()
    preferences = db_session.query(UserPreference).filter(UserPreference.user_id == user.id).all()
    assert len(memories) == 1
    assert memories[0].category == "fact"
    assert len(preferences) == 1
    assert preferences[0].kind == "style"


@pytest.mark.asyncio
async def test_llm_failure_fallback_migrates_corrections_events_and_typed_preferences(
    db_session,
    monkeypatch,
) -> None:
    from backend.app.models.memory.episodic import EpisodicMemory
    from backend.app.models.memory.user_preference import UserPreference
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.memory.extraction import MemoryExtractionService

    user = User(username="extract-fallback-rich", full_name="Fallback User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [
            (
                "user",
                "Actually, we decided to use PostgreSQL instead of MySQL. I use Rust every day.",
            ),
            ("assistant", "Understood."),
        ],
    )

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _chat(_messages, **_kwargs):
        raise RuntimeError("extraction provider unavailable")

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "chat", _chat)

    await MemoryExtractionService(
        db_session,
        embedding_service=_EmbeddingService(),
        vector_db=_VectorDB(),
    ).extract(conversation.id, user.id)

    memories = db_session.query(LongTermMemory).filter(LongTermMemory.user_id == user.id).all()
    preferences = db_session.query(UserPreference).filter(UserPreference.user_id == user.id).all()
    events = db_session.query(EpisodicMemory).filter(EpisodicMemory.user_id == user.id).all()
    assert any(memory.category == "correction" for memory in memories)
    assert {(preference.kind, preference.key) for preference in preferences} == {("expertise", "rust")}
    assert len(events) == 1
    assert events[0].context["source"] == "conversation"
    assert events[0].context["source_id"] == conversation.id


@pytest.mark.asyncio
async def test_background_extraction_failure_is_logged_and_isolated(
    monkeypatch,
    caplog,
) -> None:
    from backend.app.services.memory import extraction as extraction_module

    class _Session:
        def close(self) -> None:
            pass

    async def _fail_extract(_self, *_args, **_kwargs):
        raise RuntimeError("injected background extraction failure")

    monkeypatch.setattr(extraction_module.MemoryExtractionService, "extract", _fail_extract)
    caplog.set_level("ERROR", logger="backend.app.services.memory.extraction")

    result = await extraction_module.extract_memory_background(
        conversation_id=7,
        user_id=9,
        session_factory=_Session,
    )

    assert result == []
    assert "injected background extraction failure" in caplog.text


@pytest.mark.asyncio
async def test_schedule_memory_extraction_uses_fresh_session_and_background_task(
    monkeypatch,
) -> None:
    from backend.app.services.memory import extraction as extraction_module

    class _Session:
        def __init__(self) -> None:
            self.closed = False

        def close(self) -> None:
            self.closed = True

    session = _Session()
    captured: dict[str, object] = {}

    async def _extract(self, conversation_id, user_id, model=None):
        captured.update(
            db=self._db,
            conversation_id=conversation_id,
            user_id=user_id,
            model=model,
        )
        return []

    monkeypatch.setattr(extraction_module, "background_jobs_enabled", lambda: True)
    monkeypatch.setattr(extraction_module.MemoryExtractionService, "extract", _extract)

    task = extraction_module.schedule_memory_extraction(
        12,
        34,
        model="concrete-model",
        session_factory=lambda: session,
    )

    assert task is not None
    assert isinstance(task, asyncio.Task)
    await task
    assert captured["db"] is session
    assert captured["conversation_id"] == 12
    assert captured["user_id"] == 34
    assert captured["model"] == "concrete-model"
    assert session.closed is True


@pytest.mark.asyncio
async def test_cancel_memory_extraction_tasks_cancels_and_awaits_tasks(
    monkeypatch,
) -> None:
    from backend.app.services.memory import extraction as extraction_module

    class _Session:
        def close(self) -> None:
            pass

    async def _wait_forever(_self, *_args, **_kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(extraction_module, "background_jobs_enabled", lambda: True)
    monkeypatch.setattr(extraction_module.MemoryExtractionService, "extract", _wait_forever)

    task = extraction_module.schedule_memory_extraction(
        1,
        2,
        session_factory=_Session,
    )
    assert task is not None
    await asyncio.sleep(0)

    await extraction_module.cancel_memory_extraction_tasks()

    assert task.cancelled()


def test_legacy_conversation_extraction_methods_and_runtime_usage_are_removed() -> None:
    import inspect

    from backend.app.api.v1.interaction import conversations
    from backend.app.services.interaction.conversation import ConversationService

    assert not hasattr(ConversationService, "extract_insights")
    service_source = inspect.getsource(ConversationService)
    assert "_extract_via_llm" not in service_source
    assert "_extract_via_heuristics" not in service_source
    assert "extract_insights" not in inspect.getsource(conversations)


@pytest.mark.asyncio
async def test_reply_schedules_extraction_after_persistence_and_scheduling_failure_does_not_break_reply(
    db_session,
    monkeypatch,
    caplog,
) -> None:
    from backend.app.api.v1.interaction import conversations
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.interaction.conversation import ConversationService
    from backend.app.services.memory import providers as provider_module

    user = User(username="extract-chat", full_name="Chat User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    conversation = _create_conversation(
        db_session,
        user.id,
        [],
    )
    conversation_id = conversation.id

    monkeypatch.setattr("backend.app.db.session.SessionLocal", lambda: db_session)
    monkeypatch.setattr(
        conversations,
        "_get_svc",
        lambda db, _user_id: ConversationService(db),
    )
    monkeypatch.setattr(
        conversations,
        "_build_chat_operational_prompt",
        lambda _content: ("", 0),
    )
    monkeypatch.setattr(conversations, "schedule_conversation_index", lambda *_args: None)
    monkeypatch.setattr(provider_module, "build_default_providers", lambda _purpose: ())
    monkeypatch.setattr(provider_module, "record_retained_memory_usage", lambda *_args: 0)

    async def _resolve_model_id(_model=None):
        return "concrete-model"

    async def _resolve_context_window(_model=None, db=None):
        return 32768

    async def _chat_stream(_messages, **_kwargs):
        yield {"type": "content", "text": "Answer"}

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "resolve_context_window", _resolve_context_window)
    monkeypatch.setattr(llm_manager, "chat_stream", _chat_stream)

    scheduled_after_persistence: list[int] = []

    def _fail_schedule(conversation_id, user_id, *, model=None):
        assistant_count = (
            db_session.query(ConversationMessage)
            .filter(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.role == "assistant",
            )
            .count()
        )
        scheduled_after_persistence.append(assistant_count)
        raise RuntimeError("injected scheduling failure")

    monkeypatch.setattr(conversations, "schedule_memory_extraction", _fail_schedule)
    caplog.set_level("WARNING", logger="backend.app.api.v1.interaction.conversations")

    await conversations._generate_response_task_impl(
        conversation_id,
        "Current question",
        user_id=user.id,
        model="concrete-model",
    )

    assistant_messages = (
        db_session.query(ConversationMessage)
        .filter(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.role == "assistant",
        )
        .all()
    )
    assert scheduled_after_persistence == [1]
    assert [message.content for message in assistant_messages] == ["Answer"]
    assert "Failed to schedule memory extraction" in caplog.text
