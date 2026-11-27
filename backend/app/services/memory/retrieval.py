"""Canonical, user-scoped hybrid memory retrieval."""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.app.core.vector_db import VectorDB, get_vector_db
from backend.app.models.interaction.conversation import Conversation
from backend.app.models.memory.conversation_summary import ConversationSummary
from backend.app.models.memory.episodic import EpisodicMemory
from backend.app.models.memory.long_term_memory import LongTermMemory
from backend.app.models.memory.semantic import SemanticMemory
from backend.app.services.intelligence.embedding_service import EmbeddingService, get_embedding_service

logger = logging.getLogger(__name__)

MEMORY_COLLECTION = "cortex_memories"
CONVERSATION_COLLECTION = "cortex_conversations"
CANDIDATE_POOL_SIZE = 500
CORE_MEMORY_LIMIT = 3
VECTOR_RESULT_LIMIT = 20
CONVERSATION_RESULT_LIMIT = 3
RRF_K = 60
RECENCY_HALF_LIFE_DAYS = 30.0
STALE_AFTER_DAYS = 90.0
MIN_CONFIDENCE = 0.1

WEIGHT_SEMANTIC = 0.45
WEIGHT_KEYWORD = 0.25
WEIGHT_RECENCY = 0.15
WEIGHT_CONFIDENCE = 0.10
WEIGHT_USAGE = 0.05

CATEGORY_BOOSTS = {
    "correction": 1.25,
    "preference": 1.20,
    "fact": 1.0,
    "pattern": 1.05,
    "context": 1.0,
}


def memory_point_id(memory_id: int) -> UUID:
    """Return deterministic UUIDv5 point ID for a long-term memory."""
    return uuid5(UUID("8b6f3f4a-0f2d-4f5e-9d8c-1a2b3c4d5e6f"), str(memory_id))


def conversation_point_id(conversation_id: int) -> UUID:
    """Return deterministic UUIDv5 point ID for a conversation."""
    return uuid5(UUID("a1b2c3d4-e5f6-7890-abcd-ef1234567890"), str(conversation_id))


@dataclass(frozen=True)
class ScoredConversation:
    """One earlier-conversation summary with cross-chat relevance score."""

    summary_id: int
    conversation_id: int
    title: str
    summary: str
    topics: list[str]
    created_at: datetime | None
    score: float


@dataclass(frozen=True)
class _ConversationVectorHit:
    """One Qdrant conversation hit before ownership revalidation."""

    summary_id: int
    conversation_id: int
    score: float


@dataclass(frozen=True)
class ScoredMemory:
    """One normalized memory with component and final relevance scores."""

    memory_type: str
    memory_id: int
    title: str
    content: str
    category: str
    confidence: float
    created_at: datetime | None
    last_accessed_at: datetime | None
    access_count: int
    source: str | None
    score: float
    component_scores: dict[str, float] = field(default_factory=dict)
    is_core: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, int]:
        """Stable cross-source identity for deduplication."""
        return (self.memory_type, self.memory_id)

    @property
    def usage(self) -> int:
        """Number of times this memory has been used."""
        return self.access_count


@dataclass
class _Candidate:
    memory_type: str
    memory_id: int
    title: str
    content: str
    category: str
    confidence: float
    created_at: datetime | None
    last_accessed_at: datetime | None
    access_count: int
    source: str | None
    metadata: dict[str, Any] = field(default_factory=dict)
    keyword_score: float = 0.0
    semantic_score: float = 0.0
    rrf_score: float = 0.0
    is_core: bool = False

    @property
    def key(self) -> tuple[str, int]:
        return (self.memory_type, self.memory_id)


_TOKEN_PATTERN = re.compile(r"[\w']+", re.UNICODE)
_STOP_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "how",
    "i",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "that",
    "the",
    "this",
    "to",
    "was",
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "with",
}


def _tokens(text: str) -> set[str]:
    """Normalize text into meaningful lowercase tokens."""
    return {token for token in _TOKEN_PATTERN.findall(text.casefold()) if token not in _STOP_WORDS and len(token) > 1}


def _as_utc(value: datetime | None) -> datetime | None:
    """Return a timezone-aware UTC timestamp for ORM values."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _derive_title(content: str) -> str:
    """Use a compact first line for memory types without a title column."""
    first_line = content.strip().splitlines()[0] if content.strip() else ""
    return first_line[:120]


def _usage_score(access_count: int) -> float:
    """Map unbounded usage to [0, 1] with logarithmic growth."""
    count = max(0, access_count)
    return math.log1p(count) / math.log1p(count + 1)


def _recency_score(created_at: datetime | None, last_accessed_at: datetime | None, now: datetime) -> float:
    """Exponential recency score with a 30-day half-life."""
    effective = _as_utc(last_accessed_at) or _as_utc(created_at)
    if effective is None:
        return 0.0
    age_days = max(0.0, (now - effective).total_seconds() / 86_400.0)
    return 0.5 ** (age_days / RECENCY_HALF_LIFE_DAYS)


def _is_stale(created_at: datetime | None, last_accessed_at: datetime | None, confidence: float, now: datetime) -> bool:
    """Return whether a memory is stale by age and confidence."""
    effective = _as_utc(last_accessed_at) or _as_utc(created_at)
    if effective is None:
        return False
    age_days = max(0.0, (now - effective).total_seconds() / 86_400.0)
    return age_days > STALE_AFTER_DAYS and confidence < 0.5


class MemoryRetriever:
    """Retrieve memories through keyword, vector, and core candidate lists."""

    def __init__(
        self,
        db: Session,
        embedding_service: EmbeddingService | None = None,
        vector_db: VectorDB | None = None,
    ) -> None:
        self._db = db
        self._embedding_service = embedding_service
        self._vector_db = vector_db

    def recall(self, user_id: int, query: str, limit: int = 12) -> list[ScoredMemory]:
        """Return user-owned memories ranked by current query relevance."""
        if limit <= 0:
            return []

        now = datetime.now(timezone.utc)
        query_tokens = _tokens(query)
        vector_hits = self._vector_hits(user_id, query) if query_tokens else []
        candidates = self._load_candidates(
            user_id,
            extra_long_term_ids={key[1] for key, _ in vector_hits},
        )
        core_keys = self._core_keys(user_id)

        keyword_ranked = self._keyword_ranking(candidates, query_tokens)
        vector_ranked = [(key, score) for key, score in vector_hits if key in candidates]
        keyword_keys = [key for key, _ in keyword_ranked]
        vector_keys = [key for key, _ in vector_ranked]
        core_ranked = [key for key in core_keys if key in candidates]

        rrf_scores: dict[tuple[str, int], float] = {}
        for ranked_keys in (vector_keys, keyword_keys, core_ranked):
            for rank, key in enumerate(ranked_keys, start=1):
                rrf_scores[key] = rrf_scores.get(key, 0.0) + 1.0 / (RRF_K + rank)

        keyword_scores = dict(keyword_ranked)
        semantic_scores = dict(vector_ranked)
        rrf_ranked = sorted(rrf_scores.items(), key=lambda item: (-item[1], item[0]))
        shortlist_keys = {key for key, _ in rrf_ranked[: max(limit * 3, 50)]}
        shortlist_keys.update(core_keys)
        scored: list[tuple[_Candidate, float, bool]] = []
        for key, rrf_score in rrf_scores.items():
            if key not in shortlist_keys:
                continue
            candidate = candidates[key]
            candidate.keyword_score = keyword_scores.get(key, 0.0)
            candidate.semantic_score = semantic_scores.get(key, 0.0)
            candidate.rrf_score = rrf_score
            candidate.is_core = key in core_keys
            final_score = self._final_score(candidate, now)
            scored.append((candidate, final_score, key in core_keys))

        if not query_tokens:
            core_scored = [item for item in scored if item[2]]
            core_scored.sort(key=lambda item: (-item[0].confidence, -item[1]))
            return [self._public(candidate, score) for candidate, score, _ in core_scored[:limit]]

        eligible = [
            item
            for item in scored
            if item[0].confidence >= MIN_CONFIDENCE
            and not _is_stale(item[0].created_at, item[0].last_accessed_at, item[0].confidence, now)
        ]
        if not eligible:
            eligible = scored

        core = [item for item in eligible if item[2]]
        non_core = [item for item in eligible if not item[2]]
        non_core.sort(key=lambda item: (-item[1], -item[0].rrf_score, item[0].key))
        selected = core + non_core[: max(0, limit - len(core))]
        selected = selected[:limit]
        selected.sort(key=lambda item: (-item[1], -item[0].rrf_score, item[0].key))
        return [self._public(candidate, score) for candidate, score, _ in selected]

    def recall_conversations(
        self,
        user_id: int,
        query: str,
        current_conversation_id: int,
        limit: int = 3,
    ) -> list[ScoredConversation]:
        """Recall summaries from another conversation; current scope is required."""
        if current_conversation_id is None or limit <= 0 or not _tokens(query):
            return []
        effective_limit = min(limit, CONVERSATION_RESULT_LIMIT)
        vector_hits = self._conversation_vector_hits(
            user_id,
            query,
            current_conversation_id,
            effective_limit,
        )
        if vector_hits:
            summary_ids = [hit.summary_id for hit in vector_hits]
            scores = {hit.summary_id: hit.score for hit in vector_hits}
            payload_conversation_ids = {hit.summary_id: hit.conversation_id for hit in vector_hits}
            vector_query = (
                self._db.query(ConversationSummary, Conversation)
                .join(Conversation, Conversation.id == ConversationSummary.conversation_id)
                .filter(
                    ConversationSummary.user_id == user_id,
                    ConversationSummary.id.in_(summary_ids),
                    ConversationSummary.conversation_id != current_conversation_id,
                    Conversation.user_id == user_id,
                )
            )
            rows = vector_query.all()
            results: list[ScoredConversation] = []
            for summary, conversation in rows:
                if payload_conversation_ids.get(summary.id) != summary.conversation_id:
                    continue
                results.append(
                    ScoredConversation(
                        summary_id=summary.id,
                        conversation_id=summary.conversation_id,
                        title=conversation.title,
                        summary=summary.summary,
                        topics=list(summary.topics or []),
                        created_at=summary.created_at,
                        score=scores.get(summary.id, 0.0),
                    )
                )
            results.sort(key=lambda item: (-item.score, item.summary_id))
            if results:
                return results[:effective_limit]

        return self._conversation_keyword_fallback(
            user_id,
            query,
            current_conversation_id,
            effective_limit,
        )

    def _conversation_vector_hits(
        self,
        user_id: int,
        query: str,
        current_conversation_id: int,
        limit: int,
    ) -> list[_ConversationVectorHit]:
        try:
            embedding_service = self._embedding_service or get_embedding_service()
            vector_db = self._vector_db or get_vector_db()
            query_vector = embedding_service.embed_strict(query)
            hits = vector_db.search(
                CONVERSATION_COLLECTION,
                query_vector,
                limit=max(limit * 3, 9),
                filter_payload={"user_id": user_id},
                exclude_payload={"conversation_id": current_conversation_id},
            )
        except Exception as exc:
            logger.warning("Conversation vector recall degraded for user %d: %s", user_id, exc)
            return []

        ranked: list[_ConversationVectorHit] = []
        seen: set[int] = set()
        for hit in hits:
            payload = hit.get("payload") or {}
            if payload.get("user_id") != user_id:
                continue
            summary_id = payload.get("summary_id")
            conversation_id = payload.get("conversation_id")
            if not isinstance(summary_id, int) or summary_id in seen:
                continue
            if not isinstance(conversation_id, int):
                continue
            if conversation_id == current_conversation_id:
                continue
            score = max(0.0, min(1.0, float(hit.get("score", 0.0))))
            if score <= 0:
                continue
            seen.add(summary_id)
            ranked.append(
                _ConversationVectorHit(
                    summary_id=summary_id,
                    conversation_id=conversation_id,
                    score=score,
                )
            )
        return ranked

    def _conversation_keyword_fallback(
        self,
        user_id: int,
        query: str,
        current_conversation_id: int,
        limit: int,
    ) -> list[ScoredConversation]:
        fallback_query = (
            self._db.query(ConversationSummary, Conversation)
            .join(Conversation, Conversation.id == ConversationSummary.conversation_id)
            .filter(
                ConversationSummary.user_id == user_id,
                ConversationSummary.conversation_id != current_conversation_id,
                Conversation.user_id == user_id,
            )
        )
        rows = fallback_query.order_by(ConversationSummary.created_at.desc()).limit(100).all()
        query_tokens = _tokens(query)
        candidates: list[ScoredConversation] = []
        for summary, conversation in rows:
            summary_tokens = _tokens(
                f"{conversation.title} {summary.title} {summary.summary} {' '.join(summary.topics or [])}"
            )
            score = len(query_tokens & summary_tokens) / len(query_tokens) if query_tokens else 0.0
            if score <= 0:
                continue
            candidates.append(
                ScoredConversation(
                    summary_id=summary.id,
                    conversation_id=summary.conversation_id,
                    title=conversation.title,
                    summary=summary.summary,
                    topics=list(summary.topics or []),
                    created_at=summary.created_at,
                    score=score,
                )
            )
        candidates.sort(
            key=lambda item: (
                -item.score,
                -(item.created_at.timestamp() if item.created_at else 0.0),
                item.summary_id,
            )
        )
        return candidates[:limit]

    def _load_candidates(
        self,
        user_id: int,
        extra_long_term_ids: set[int],
    ) -> dict[tuple[str, int], _Candidate]:
        """Load bounded, user-scoped rows from all canonical memory tables."""
        candidates: dict[tuple[str, int], _Candidate] = {}

        long_term_rows = (
            self._db.query(LongTermMemory)
            .filter(
                LongTermMemory.user_id == user_id,
                LongTermMemory.is_active.is_(True),
            )
            .order_by(LongTermMemory.confidence.desc(), LongTermMemory.created_at.desc())
            .limit(CANDIDATE_POOL_SIZE)
            .all()
        )
        loaded_long_term_ids = {memory.id for memory in long_term_rows}
        missing_ids = extra_long_term_ids - loaded_long_term_ids
        if missing_ids:
            long_term_rows.extend(
                self._db.query(LongTermMemory)
                .filter(
                    LongTermMemory.user_id == user_id,
                    LongTermMemory.is_active.is_(True),
                    LongTermMemory.id.in_(missing_ids),
                )
                .all()
            )

        for memory in long_term_rows:
            candidate = _Candidate(
                memory_type="long_term",
                memory_id=memory.id,
                title=memory.title,
                content=memory.content,
                category=memory.category,
                confidence=memory.confidence,
                created_at=memory.created_at,
                last_accessed_at=memory.last_accessed_at,
                access_count=memory.access_count,
                source=memory.source,
            )
            candidates[candidate.key] = candidate

        semantic_rows = (
            self._db.query(SemanticMemory)
            .filter(SemanticMemory.user_id == user_id)
            .order_by(SemanticMemory.confidence.desc(), SemanticMemory.created_at.desc())
            .limit(CANDIDATE_POOL_SIZE)
            .all()
        )
        for semantic_memory in semantic_rows:
            candidate = _Candidate(
                memory_type="semantic",
                memory_id=semantic_memory.id,
                title=_derive_title(semantic_memory.content),
                content=semantic_memory.content,
                category=semantic_memory.category or "context",
                confidence=semantic_memory.confidence,
                created_at=semantic_memory.created_at,
                last_accessed_at=semantic_memory.last_accessed,
                access_count=semantic_memory.access_count,
                source=semantic_memory.source,
            )
            candidates[candidate.key] = candidate

        now = datetime.now(timezone.utc)
        episodic_rows = (
            self._db.query(EpisodicMemory)
            .filter(
                EpisodicMemory.user_id == user_id,
                or_(EpisodicMemory.expires_at.is_(None), EpisodicMemory.expires_at > now),
            )
            .order_by(EpisodicMemory.created_at.desc())
            .limit(CANDIDATE_POOL_SIZE)
            .all()
        )
        for episodic_memory in episodic_rows:
            candidate = _Candidate(
                memory_type="episodic",
                memory_id=episodic_memory.id,
                title=_derive_title(episodic_memory.content),
                content=episodic_memory.content,
                category="context",
                confidence=episodic_memory.confidence,
                created_at=episodic_memory.created_at,
                last_accessed_at=episodic_memory.last_accessed,
                access_count=episodic_memory.access_count,
                source=None,
                metadata={
                    "emotion": episodic_memory.emotion,
                    "importance": episodic_memory.importance,
                },
            )
            candidates[candidate.key] = candidate

        return candidates

    def _core_keys(self, user_id: int) -> list[tuple[str, int]]:
        """Return top active long-term identities by confidence."""
        rows = (
            self._db.query(LongTermMemory)
            .filter(
                LongTermMemory.user_id == user_id,
                LongTermMemory.is_active.is_(True),
            )
            .order_by(LongTermMemory.confidence.desc(), LongTermMemory.created_at.desc())
            .limit(CORE_MEMORY_LIMIT)
            .all()
        )
        return [("long_term", memory.id) for memory in rows]

    @staticmethod
    def _keyword_ranking(
        candidates: dict[tuple[str, int], _Candidate],
        query_tokens: set[str],
    ) -> list[tuple[tuple[str, int], float]]:
        """Rank candidates by normalized query-token overlap."""
        if not query_tokens:
            return []
        ranked: list[tuple[tuple[str, int], float]] = []
        for key, candidate in candidates.items():
            candidate_tokens = _tokens(f"{candidate.title} {candidate.content}")
            overlap = len(query_tokens & candidate_tokens) / len(query_tokens)
            if overlap > 0:
                ranked.append((key, overlap))
        ranked.sort(key=lambda item: (-item[1], -candidates[item[0]].confidence, item[0]))
        return ranked

    def _vector_hits(self, user_id: int, query: str) -> list[tuple[tuple[str, int], float]]:
        """Return ranked user-owned vector hits, degrading to an empty list."""
        try:
            embedding_service = self._embedding_service or get_embedding_service()
            vector_db = self._vector_db or get_vector_db()
            query_vector = embedding_service.embed_strict(query)
            hits = vector_db.search(
                MEMORY_COLLECTION,
                query_vector,
                limit=VECTOR_RESULT_LIMIT,
                filter_payload={"user_id": user_id},
            )
        except Exception as exc:
            logger.warning("Vector recall degraded for user %d: %s", user_id, exc)
            return []

        ranked: list[tuple[tuple[str, int], float]] = []
        seen: set[tuple[str, int]] = set()
        for hit in hits:
            payload = hit.get("payload") or {}
            if payload.get("user_id") != user_id:
                continue
            memory_id = payload.get("memory_id")
            if not isinstance(memory_id, int):
                continue
            key = ("long_term", memory_id)
            if key in seen:
                continue
            seen.add(key)
            score = max(0.0, min(1.0, float(hit.get("score", 0.0))))
            ranked.append((key, score))
        return ranked

    @staticmethod
    def _final_score(candidate: _Candidate, now: datetime) -> float:
        """Calculate weighted final score and exact category multiplier."""
        category_boost = CATEGORY_BOOSTS.get(candidate.category.casefold(), 1.0)
        recency = _recency_score(candidate.created_at, candidate.last_accessed_at, now)
        confidence = max(0.0, min(1.0, candidate.confidence))
        usage = _usage_score(candidate.access_count)
        base_score = (
            WEIGHT_SEMANTIC * candidate.semantic_score
            + WEIGHT_KEYWORD * candidate.keyword_score
            + WEIGHT_RECENCY * recency
            + WEIGHT_CONFIDENCE * confidence
            + WEIGHT_USAGE * usage
        )
        candidate.metadata["recency"] = recency
        candidate.metadata["confidence_score"] = confidence
        candidate.metadata["usage_score"] = usage
        candidate.metadata["category_boost"] = category_boost
        return base_score * category_boost

    @staticmethod
    def _public(candidate: _Candidate, score: float) -> ScoredMemory:
        """Convert an internal candidate to the public result type."""
        return ScoredMemory(
            memory_type=candidate.memory_type,
            memory_id=candidate.memory_id,
            title=candidate.title,
            content=candidate.content,
            category=candidate.category,
            confidence=candidate.confidence,
            created_at=candidate.created_at,
            last_accessed_at=candidate.last_accessed_at,
            access_count=candidate.access_count,
            source=candidate.source,
            score=score,
            component_scores={
                "rrf": candidate.rrf_score,
                "semantic": candidate.semantic_score,
                "keyword": candidate.keyword_score,
                "recency": candidate.metadata.get("recency", 0.0),
                "confidence": candidate.metadata.get("confidence_score", 0.0),
                "usage": candidate.metadata.get("usage_score", 0.0),
                "category_boost": candidate.metadata.get("category_boost", 1.0),
            },
            is_core=candidate.is_core,
            metadata=dict(candidate.metadata),
        )
