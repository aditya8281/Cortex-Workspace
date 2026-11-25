"""Behavior tests for canonical hybrid memory retrieval."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from backend.app.core.vector_db import VectorDB
from backend.app.models.memory.episodic import EpisodicMemory
from backend.app.models.memory.long_term_memory import LongTermMemory
from backend.app.models.memory.semantic import SemanticMemory
from backend.app.services.intelligence.embedding_service import EmbeddingService
from backend.app.services.memory.long_term import LongTermMemoryService
from backend.app.services.memory.memory_search import MemorySearchService
from backend.app.services.memory.retrieval import MemoryRetriever, ScoredMemory, memory_point_id


class FakeEmbeddingService:
    def embed_strict(self, text: str) -> list[float]:
        return [0.1, 0.2, 0.3]


class FakeVectorDB:
    def __init__(self, hits: list[dict]):
        self.hits = hits
        self.calls: list[dict] = []

    def search(self, collection, query, limit=10, filter_payload=None):
        self.calls.append(
            {
                "collection": collection,
                "query": query,
                "limit": limit,
                "filter_payload": filter_payload,
            }
        )
        return self.hits


class RecordingVectorDB:
    def __init__(self, success: bool = True):
        self.success = success
        self.calls: list[tuple[str, list[dict]]] = []

    def upsert(self, collection: str, points: list[dict]) -> bool:
        self.calls.append((collection, points))
        return self.success


class FailingVectorDB:
    def search(self, collection, query, limit=10, filter_payload=None):
        raise RuntimeError("Qdrant unavailable")


class FailingEmbeddingService:
    def embed_strict(self, text: str) -> list[float]:
        raise RuntimeError("Ollama unavailable")


class FakeRetriever:
    def __init__(self, results: list[ScoredMemory]):
        self.results = results

    def recall(self, user_id: int, query: str, limit: int = 12) -> list[ScoredMemory]:
        return self.results[:limit]


@pytest.fixture(autouse=True)
def isolate_default_external_services(monkeypatch):
    """Keep tests deterministic unless they inject explicit fakes."""
    from backend.app.services.memory import retrieval as retrieval_module

    monkeypatch.setattr(retrieval_module, "get_embedding_service", FailingEmbeddingService)
    monkeypatch.setattr(retrieval_module, "get_vector_db", lambda: FakeVectorDB([]))


def test_memory_search_service_delegates_relevance_to_canonical_retriever(db_session):
    now = datetime.now(timezone.utc)
    canonical = ScoredMemory(
        memory_type="semantic",
        memory_id=7,
        title="Canonical result",
        content="Database migration checkpoint",
        category="fact",
        confidence=0.9,
        created_at=now,
        last_accessed_at=now,
        access_count=0,
        source="conversation",
        score=0.8,
        component_scores={"keyword": 1.0},
    )
    service = MemorySearchService(db_session, retriever=FakeRetriever([canonical]))

    results = service.search(user_id=1, query="database migration")

    assert results == [
        {
            "type": "semantic",
            "id": 7,
            "title": "Canonical result",
            "content": "Database migration checkpoint",
            "category": "fact",
            "confidence": 0.9,
            "source": "conversation",
            "created_at": now.isoformat(),
            "score": 0.8,
        }
    ]


def test_keyword_overlap_finds_memory_without_whole_sentence_match(db_session):
    memory = LongTermMemory(
        user_id=1,
        category="preference",
        title="Python explanation style",
        content="User prefers concise Python explanations",
        confidence=0.9,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add(memory)
    db_session.commit()

    results = MemoryRetriever(db_session).recall(
        user_id=1,
        query="How should Python code explanations be delivered?",
    )

    assert [result.memory_id for result in results] == [memory.id]
    assert results[0].component_scores["keyword"] > 0


def test_vector_result_contributes_semantic_similarity_and_filters_user(db_session):
    memory = LongTermMemory(
        user_id=1,
        category="fact",
        title="Infrastructure",
        content="User operates Kubernetes clusters",
        confidence=0.9,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add(memory)
    db_session.commit()
    vector_db = FakeVectorDB(
        [
            {
                "id": "point-id",
                "score": 0.92,
                "payload": {"user_id": 1, "memory_id": memory.id},
            }
        ]
    )

    results = MemoryRetriever(
        db_session,
        embedding_service=FakeEmbeddingService(),
        vector_db=vector_db,
    ).recall(user_id=1, query="distributed infrastructure")

    assert len(results) == 1
    assert results[0].memory_id == memory.id
    assert results[0].component_scores["semantic"] == 0.92
    assert vector_db.calls == [
        {
            "collection": "cortex_memories",
            "query": [0.1, 0.2, 0.3],
            "limit": 20,
            "filter_payload": {"user_id": 1},
        }
    ]


def test_high_confidence_core_memory_is_retained_for_unrelated_query(db_session):
    core = LongTermMemory(
        user_id=1,
        category="fact",
        title="Identity",
        content="User is a backend engineer",
        confidence=0.98,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add(core)
    db_session.commit()

    results = MemoryRetriever(db_session).recall(user_id=1, query="unrelated database question")

    assert [result.memory_id for result in results] == [core.id]
    assert results[0].is_core is True
    assert results[0].component_scores["rrf"] > 0


def test_rrf_fusion_deduplicates_memory_from_multiple_lists(db_session):
    target = LongTermMemory(
        user_id=1,
        category="fact",
        title="Shared topic",
        content="Database migration notes",
        confidence=0.4,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add(target)
    for index in range(3):
        db_session.add(
            LongTermMemory(
                user_id=1,
                category="fact",
                title=f"Core {index}",
                content=f"Identity fact {index}",
                confidence=0.9,
                access_count=0,
                tags=[],
                is_active=True,
            )
        )
    db_session.commit()
    vector_db = FakeVectorDB(
        [
            {
                "id": "point-id",
                "score": 0.8,
                "payload": {"user_id": 1, "memory_id": target.id},
            }
        ]
    )

    results = MemoryRetriever(
        db_session,
        embedding_service=FakeEmbeddingService(),
        vector_db=vector_db,
    ).recall(user_id=1, query="database migration")

    target_results = [result for result in results if result.memory_id == target.id]
    assert len(target_results) == 1
    assert target_results[0].component_scores["rrf"] > 1 / 61


def test_category_boosts_use_exact_multipliers(db_session):
    for category in ("correction", "preference", "fact", "pattern", "context"):
        db_session.add(
            SemanticMemory(
                user_id=1,
                content="Database migration checkpoint",
                category=category,
                confidence=0.8,
                access_count=0,
            )
        )
    db_session.commit()

    results = MemoryRetriever(db_session).recall(user_id=1, query="database migration")
    scores = {result.category: result.score for result in results}
    base_score = scores["fact"]

    assert scores["correction"] == pytest.approx(base_score * 1.25)
    assert scores["preference"] == pytest.approx(base_score * 1.20)
    assert scores["fact"] == pytest.approx(base_score * 1.0)
    assert scores["pattern"] == pytest.approx(base_score * 1.05)
    assert scores["context"] == pytest.approx(base_score * 1.0)


def test_recency_uses_30_day_half_life(db_session):
    now = datetime.now(timezone.utc)
    recent = SemanticMemory(
        user_id=1,
        content="Database migration checkpoint",
        category="fact",
        confidence=0.8,
        access_count=0,
        created_at=now,
    )
    old = SemanticMemory(
        user_id=1,
        content="Database migration checkpoint",
        category="fact",
        confidence=0.8,
        access_count=0,
        created_at=now - timedelta(days=60),
    )
    db_session.add_all([recent, old])
    db_session.commit()

    results = MemoryRetriever(db_session).recall(user_id=1, query="database migration")
    scores = {result.memory_id: result for result in results}

    assert scores[recent.id].component_scores["recency"] == pytest.approx(1.0, abs=0.01)
    assert scores[old.id].component_scores["recency"] == pytest.approx(0.25, abs=0.01)
    assert scores[recent.id].score > scores[old.id].score


def test_confidence_affects_score(db_session):
    low = SemanticMemory(
        user_id=1,
        content="Database migration checkpoint",
        category="fact",
        confidence=0.4,
        access_count=0,
    )
    high = SemanticMemory(
        user_id=1,
        content="Database migration checkpoint",
        category="fact",
        confidence=0.9,
        access_count=0,
    )
    db_session.add_all([low, high])
    db_session.commit()

    results = MemoryRetriever(db_session).recall(user_id=1, query="database migration")
    scores = {result.memory_id: result for result in results}

    assert scores[high.id].component_scores["confidence"] == 0.9
    assert scores[low.id].component_scores["confidence"] == 0.4
    assert scores[high.id].score > scores[low.id].score


def test_usage_affects_score_with_log_scaling(db_session):
    unused = SemanticMemory(
        user_id=1,
        content="Database migration checkpoint",
        category="fact",
        confidence=0.8,
        access_count=0,
    )
    used = SemanticMemory(
        user_id=1,
        content="Database migration checkpoint",
        category="fact",
        confidence=0.8,
        access_count=100,
    )
    db_session.add_all([unused, used])
    db_session.commit()

    results = MemoryRetriever(db_session).recall(user_id=1, query="database migration")
    scores = {result.memory_id: result for result in results}

    assert scores[unused.id].component_scores["usage"] == 0.0
    assert scores[used.id].component_scores["usage"] > 0.9
    assert scores[used.id].score > scores[unused.id].score


def test_user_two_never_sees_user_one_memory(db_session):
    db_session.add(
        LongTermMemory(
            user_id=1,
            category="fact",
            title="Private fact",
            content="User one private database credential",
            confidence=0.9,
            access_count=0,
            tags=[],
            is_active=True,
        )
    )
    db_session.commit()

    results = MemoryRetriever(db_session).recall(user_id=2, query="database credential")

    assert results == []


def test_vector_payload_cannot_cross_user_boundary(db_session):
    other_user_memory = LongTermMemory(
        user_id=2,
        category="fact",
        title="Private fact",
        content="User two private database credential",
        confidence=0.9,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add(other_user_memory)
    db_session.commit()
    vector_db = FakeVectorDB(
        [
            {
                "id": "point-id",
                "score": 0.99,
                "payload": {"user_id": 2, "memory_id": other_user_memory.id},
            }
        ]
    )

    results = MemoryRetriever(
        db_session,
        embedding_service=FakeEmbeddingService(),
        vector_db=vector_db,
    ).recall(user_id=1, query="database credential")

    assert results == []


def test_keyword_candidates_include_semantic_and_episodic_memories(db_session):
    semantic = SemanticMemory(
        user_id=1,
        content="Semantic database migration note",
        category="fact",
        confidence=0.8,
        access_count=0,
    )
    episodic = EpisodicMemory(
        user_id=1,
        content="Episodic database migration event",
        confidence=0.8,
        access_count=0,
    )
    db_session.add_all([semantic, episodic])
    db_session.commit()

    results = MemoryRetriever(db_session).recall(user_id=1, query="database migration")

    assert {result.key for result in results} == {
        ("semantic", semantic.id),
        ("episodic", episodic.id),
    }


@patch("backend.app.core.vector_db.QdrantClient")
def test_vector_db_upsert_reports_qdrant_success(mock_qdrant_cls):
    mock_client = mock_qdrant_cls.return_value
    mock_client.collection_exists.return_value = True

    assert VectorDB().upsert("cortex_memories", [{"id": 1, "vector": [0.1]}]) is True


@patch("backend.app.core.vector_db.QdrantClient")
def test_vector_db_upsert_raises_on_qdrant_failure(mock_qdrant_cls):
    mock_client = mock_qdrant_cls.return_value
    mock_client.collection_exists.return_value = True
    mock_client.upsert.side_effect = RuntimeError("write failed")

    with pytest.raises(RuntimeError, match="Qdrant upsert failed"):
        VectorDB().upsert("cortex_memories", [{"id": 1, "vector": [0.1]}])


def test_long_term_create_upserts_valid_uuid_point_and_embedding_id(db_session):
    vector_db = RecordingVectorDB(success=True)
    service = LongTermMemoryService(
        db_session,
        embedding_service=FakeEmbeddingService(),
        vector_db=vector_db,
    )

    memory = service.create(
        user_id=1,
        category="fact",
        title="Deployment target",
        content="Production runs on Kubernetes",
    )

    assert memory.embedding_id == str(memory_point_id(memory.id))
    collection, points = vector_db.calls[0]
    assert collection == "cortex_memories"
    assert points[0]["id"] == memory_point_id(memory.id)
    assert points[0]["payload"]["user_id"] == 1
    assert points[0]["payload"]["memory_id"] == memory.id


def test_long_term_create_keeps_db_row_when_vector_upsert_fails(db_session):
    vector_db = RecordingVectorDB(success=False)
    service = LongTermMemoryService(
        db_session,
        embedding_service=FakeEmbeddingService(),
        vector_db=vector_db,
    )

    memory = service.create(
        user_id=1,
        category="fact",
        title="Deployment target",
        content="Production runs on Kubernetes",
    )

    assert memory.id is not None
    assert memory.embedding_id is None


def test_long_term_create_keeps_db_row_when_embedding_fails(db_session):
    service = LongTermMemoryService(
        db_session,
        embedding_service=FailingEmbeddingService(),
        vector_db=RecordingVectorDB(success=True),
    )

    memory = service.create(
        user_id=1,
        category="fact",
        title="Deployment target",
        content="Production runs on Kubernetes",
    )

    assert memory.id is not None
    assert memory.embedding_id is None


def test_long_term_update_reembeds_same_uuid_point(db_session):
    vector_db = RecordingVectorDB(success=True)
    service = LongTermMemoryService(
        db_session,
        embedding_service=FakeEmbeddingService(),
        vector_db=vector_db,
    )
    memory = service.create(
        user_id=1,
        category="fact",
        title="Deployment target",
        content="Production runs on Kubernetes",
    )

    updated = service.update(
        user_id=1,
        memory_id=memory.id,
        category="correction",
        title="Corrected deployment target",
        content="Production runs on Docker Swarm",
    )

    assert updated is not None
    assert updated.category == "correction"
    assert len(vector_db.calls) == 2
    _, points = vector_db.calls[1]
    assert points[0]["id"] == memory_point_id(memory.id)
    assert points[0]["payload"]["category"] == "correction"


def test_memory_point_id_is_deterministic_uuid():
    first = memory_point_id(42)
    second = memory_point_id(42)

    assert first == second
    assert first != memory_point_id(43)
    assert first.version == 5


def test_strict_embedding_rejects_deterministic_mock_backend():
    service = EmbeddingService()
    service._backend = "mock"

    with pytest.raises(RuntimeError, match="real embedding backend"):
        service.embed_strict("semantic query")


def test_qdrant_failure_returns_keyword_and_core_candidates(db_session):
    keyword_memory = LongTermMemory(
        user_id=1,
        category="fact",
        title="Database",
        content="Database migration checkpoint",
        confidence=0.8,
        access_count=0,
        tags=[],
        is_active=True,
    )
    core_memory = LongTermMemory(
        user_id=1,
        category="fact",
        title="Identity",
        content="User is a backend engineer",
        confidence=0.95,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add_all([keyword_memory, core_memory])
    db_session.commit()

    results = MemoryRetriever(
        db_session,
        embedding_service=FakeEmbeddingService(),
        vector_db=FailingVectorDB(),
    ).recall(user_id=1, query="database migration")

    assert {result.memory_id for result in results} == {keyword_memory.id, core_memory.id}
    assert all(result.component_scores["semantic"] == 0 for result in results)


def test_empty_query_returns_top_three_core_identities(db_session):
    memories = []
    for index, confidence in enumerate((0.4, 0.95, 0.7, 0.99)):
        memory = LongTermMemory(
            user_id=1,
            category="fact",
            title=f"Identity {index}",
            content=f"User identity fact {index}",
            confidence=confidence,
            access_count=0,
            tags=[],
            is_active=True,
        )
        memories.append(memory)
        db_session.add(memory)
    db_session.commit()

    results = MemoryRetriever(db_session).recall(user_id=1, query="")

    assert len(results) == 3
    assert {result.memory_id for result in results} == {memories[1].id, memories[2].id, memories[3].id}


def test_stale_low_confidence_memory_is_excluded_when_fresh_match_exists(db_session):
    now = datetime.now(timezone.utc)
    stale = SemanticMemory(
        user_id=1,
        content="Database migration checkpoint",
        category="fact",
        confidence=0.4,
        access_count=0,
        last_accessed=now - timedelta(days=100),
    )
    fresh = SemanticMemory(
        user_id=1,
        content="Database migration checkpoint",
        category="fact",
        confidence=0.8,
        access_count=0,
        last_accessed=now,
    )
    db_session.add_all([stale, fresh])
    db_session.commit()

    results = MemoryRetriever(db_session).recall(user_id=1, query="database migration")

    assert [result.memory_id for result in results] == [fresh.id]


def test_stale_memory_is_retained_when_it_is_only_match(db_session):
    stale = SemanticMemory(
        user_id=1,
        content="Database migration checkpoint",
        category="fact",
        confidence=0.4,
        access_count=0,
        last_accessed=datetime.now(timezone.utc) - timedelta(days=100),
    )
    db_session.add(stale)
    db_session.commit()

    results = MemoryRetriever(db_session).recall(user_id=1, query="database migration")

    assert [result.memory_id for result in results] == [stale.id]


def test_low_confidence_memory_is_excluded_when_valid_core_exists(db_session):
    low = SemanticMemory(
        user_id=1,
        content="Database migration checkpoint",
        category="fact",
        confidence=0.05,
        access_count=0,
    )
    core = LongTermMemory(
        user_id=1,
        category="fact",
        title="Identity",
        content="User is a backend engineer",
        confidence=0.9,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add_all([low, core])
    db_session.commit()

    results = MemoryRetriever(db_session).recall(user_id=1, query="database migration")

    assert [result.memory_id for result in results] == [core.id]


def test_ollama_failure_returns_keyword_and_core_candidates(db_session):
    keyword_memory = LongTermMemory(
        user_id=1,
        category="fact",
        title="Database",
        content="Database migration checkpoint",
        confidence=0.8,
        access_count=0,
        tags=[],
        is_active=True,
    )
    core_memory = LongTermMemory(
        user_id=1,
        category="fact",
        title="Identity",
        content="User is a backend engineer",
        confidence=0.95,
        access_count=0,
        tags=[],
        is_active=True,
    )
    db_session.add_all([keyword_memory, core_memory])
    db_session.commit()

    results = MemoryRetriever(
        db_session,
        embedding_service=FailingEmbeddingService(),
        vector_db=FakeVectorDB([]),
    ).recall(user_id=1, query="database migration")

    assert {result.memory_id for result in results} == {keyword_memory.id, core_memory.id}
    assert all(result.component_scores["semantic"] == 0 for result in results)
