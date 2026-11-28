"""Conversation summary indexing for cross-chat recall."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID, uuid5

from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from backend.app.core.logging import copy_request_id_context, restore_request_id_context
from backend.app.core.vector_db import VectorDB, get_vector_db
from backend.app.models.interaction.conversation import Conversation, ConversationMessage
from backend.app.models.memory.conversation_summary import ConversationSummary
from backend.app.models.memory.long_term_memory import LongTermMemory
from backend.app.services.intelligence.embedding_service import (
    EmbeddingService,
    get_embedding_service,
)

logger = logging.getLogger(__name__)

_CONVERSATION_INDEX_TASKS: set[asyncio.Task[Any]] = set()

CONVERSATION_COLLECTION = "cortex_conversations"
MAX_SUMMARY_MESSAGES = 40
MAX_SUMMARY_INPUT_TOKENS = 4000
MAX_SUMMARY_TOKENS = 300
_SUMMARY_NAMESPACE = UUID("ca13a9f6-1642-4fb1-b52a-d08cb670f9a2")
SUMMARY_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "title": {"type": "string", "maxLength": 255},
        "summary": {"type": "string"},
        "topics": {
            "type": "array",
            "maxItems": 5,
            "items": {"type": "string", "maxLength": 64},
        },
    },
    "required": ["title", "summary", "topics"],
}


class SummaryMessageLike(Protocol):
    """Message attributes needed by conversation summarization."""

    @property
    def id(self) -> int: ...

    @property
    def role(self) -> str: ...

    @property
    def content(self) -> str: ...


@dataclass(frozen=True)
class _BoundedSummaryMessage:
    """Message copy used when an oversized turn needs deterministic clipping."""

    id: int
    role: str
    content: str


Summarizer = Callable[[list[SummaryMessageLike]], Awaitable[dict[str, Any]]]
SessionFactory = Callable[[], Session]


def summary_point_id(summary_id: int) -> UUID:
    """Return deterministic Qdrant-compatible UUID for a summary."""
    return uuid5(_SUMMARY_NAMESPACE, str(summary_id))


def _default_session_factory() -> Session:
    from backend.app.db.session import SessionLocal

    return SessionLocal()


async def run_conversation_index_backfill(
    session_factory: SessionFactory | None = None,
    *,
    user_id: int | None = None,
    limit: int = 100,
) -> list[ConversationSummary]:
    """Run one bounded backfill/repair batch in a fresh database session."""
    factory = session_factory or _default_session_factory
    db = factory()
    try:
        return await ConversationIndexer(db).index_pending(user_id=user_id, limit=limit)
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            logger.debug("Conversation backfill rollback failed", exc_info=True)
        logger.warning("Conversation indexing backfill failed: %s", exc)
        return []
    finally:
        try:
            db.close()
        except Exception:
            logger.debug("Conversation backfill session close failed", exc_info=True)


async def index_conversation_background(
    conversation_id: int,
    user_id: int,
    *,
    session_factory: SessionFactory | None = None,
) -> ConversationSummary | None:
    """Index one reply range without coupling failures to the chat response."""
    factory = session_factory or _default_session_factory
    db = factory()
    try:
        return await ConversationIndexer(db).index_conversation(conversation_id, user_id)
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            logger.debug("Conversation indexing rollback failed", exc_info=True)
        logger.warning(
            "Background conversation indexing failed for conversation %d: %s",
            conversation_id,
            exc,
        )
        return None
    finally:
        try:
            db.close()
        except Exception:
            logger.debug("Conversation indexing session close failed", exc_info=True)


def background_jobs_enabled() -> bool:
    """Return whether in-process background jobs may run in this process."""
    return "pytest" not in sys.modules


def _conversation_index_task_done(task: asyncio.Task[Any]) -> None:
    _CONVERSATION_INDEX_TASKS.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.error("Background conversation indexing task failed: %s", error)


def schedule_conversation_index(
    conversation_id: int,
    user_id: int,
    *,
    session_factory: SessionFactory | None = None,
) -> asyncio.Task[Any] | None:
    """Schedule one bounded indexing task without blocking the caller."""
    if not background_jobs_enabled():
        return None
    factory = session_factory or _default_session_factory
    ctx = copy_request_id_context()
    async def _wrapped() -> Any:
        restore_request_id_context(ctx)
        return await index_conversation_background(
            conversation_id,
            user_id,
            session_factory=factory,
        )
    task = asyncio.create_task(_wrapped())
    _CONVERSATION_INDEX_TASKS.add(task)
    task.add_done_callback(_conversation_index_task_done)
    return task


async def cancel_conversation_index_tasks() -> None:
    """Cancel and await outstanding per-reply indexing tasks."""
    tasks = list(_CONVERSATION_INDEX_TASKS)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _CONVERSATION_INDEX_TASKS.clear()


class ConversationIndexer:
    """Create and repair compact summaries for cross-conversation retrieval."""

    def __init__(
        self,
        db: Session,
        *,
        summarizer: Summarizer | None = None,
        embedding_service: EmbeddingService | None = None,
        vector_db: VectorDB | None = None,
    ) -> None:
        self._db = db
        self._summarizer = summarizer or self._summarize_with_llm
        self._embedding_service = embedding_service
        self._vector_db = vector_db

    async def index_conversation(
        self,
        conversation_id: int,
        user_id: int,
    ) -> ConversationSummary | None:
        """Index one new message range for one conversation owner."""
        conversation = (
            self._db.query(Conversation)
            .filter(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
            .first()
        )
        if conversation is None:
            return None

        latest_summary = (
            self._db.query(ConversationSummary)
            .filter(
                ConversationSummary.conversation_id == conversation_id,
                ConversationSummary.user_id == user_id,
            )
            .order_by(ConversationSummary.message_to.desc())
            .first()
        )
        after_id = latest_summary.message_to if latest_summary is not None else 0
        messages = (
            self._db.query(ConversationMessage)
            .join(Conversation, Conversation.id == ConversationMessage.conversation_id)
            .filter(
                ConversationMessage.conversation_id == conversation_id,
                Conversation.user_id == user_id,
                ConversationMessage.id > after_id,
            )
            .order_by(ConversationMessage.id.asc())
            .limit(MAX_SUMMARY_MESSAGES + 1)
            .all()
        )
        if not messages:
            return latest_summary

        complete_assistant = self._first_complete_assistant(
            conversation_id=conversation_id,
            user_id=user_id,
            after_id=after_id,
        )
        if complete_assistant is not None:
            tail_messages = self._complete_turn_tail(
                complete_assistant=complete_assistant,
                conversation_id=conversation_id,
                user_id=user_id,
                after_id=after_id,
            )
            messages_by_id = {message.id: message for message in messages}
            messages_by_id.update({message.id: message for message in tail_messages})
            messages = sorted(messages_by_id.values(), key=lambda message: message.id)

        block = self._select_message_block(messages)
        if not block:
            return latest_summary
        message_from = block[0].id
        message_to = block[-1].id

        existing = (
            self._db.query(ConversationSummary)
            .filter(
                ConversationSummary.conversation_id == conversation_id,
                ConversationSummary.user_id == user_id,
                ConversationSummary.message_from == message_from,
            )
            .first()
        )
        if existing is not None:
            return existing

        try:
            summary_payload = await self._summarizer(block)
            title, summary_text, topics = self._validate_summary(summary_payload, block)
        except Exception:
            self._db.rollback()
            raise
        summary = ConversationSummary(
            user_id=user_id,
            conversation_id=conversation_id,
            message_from=message_from,
            message_to=message_to,
            title=title,
            summary=summary_text,
            topics=topics,
        )
        self._db.add(summary)
        try:
            self._db.commit()
        except IntegrityError:
            self._db.rollback()
            existing = (
                self._db.query(ConversationSummary)
                .filter(
                    ConversationSummary.conversation_id == conversation_id,
                    ConversationSummary.user_id == user_id,
                    ConversationSummary.message_from == message_from,
                )
                .first()
            )
            if existing is not None:
                return existing
            raise
        except Exception:
            self._db.rollback()
            raise
        self._db.refresh(summary)

        await self._embed_summary(summary)
        self._db.refresh(summary)
        return summary

    async def index_pending(
        self,
        user_id: int | None = None,
        limit: int = 100,
    ) -> list[ConversationSummary]:
        """Index missing ranges and repair missing vector embeddings."""
        if limit <= 0:
            return []

        latest_summary_to = (
            select(func.coalesce(func.max(ConversationSummary.message_to), 0))
            .where(
                ConversationSummary.conversation_id == Conversation.id,
                ConversationSummary.user_id == Conversation.user_id,
            )
            .correlate(Conversation)
            .scalar_subquery()
        )
        user_message = aliased(ConversationMessage)
        assistant_message = aliased(ConversationMessage)
        ready_turn_exists = (
            select(1)
            .select_from(user_message)
            .where(
                user_message.conversation_id == Conversation.id,
                user_message.role == "user",
                user_message.id > latest_summary_to,
                exists(
                    select(1)
                    .select_from(assistant_message)
                    .where(
                        assistant_message.conversation_id == user_message.conversation_id,
                        assistant_message.id > user_message.id,
                        assistant_message.role == "assistant",
                    )
                ),
            )
            .correlate(Conversation)
            .exists()
        )
        query = self._db.query(Conversation).filter(ready_turn_exists)
        if user_id is not None:
            query = query.filter(Conversation.user_id == user_id)
        conversations = query.order_by(Conversation.updated_at.asc(), Conversation.id.asc()).limit(limit).all()

        indexed: list[ConversationSummary] = []
        remaining_blocks = limit
        pending_conversations = list(conversations)
        # Track failed conversations for retry (P1-42)
        failed: list[tuple[int, str]] = []
        while pending_conversations and remaining_blocks > 0:
            next_round: list[Conversation] = []
            for position, conversation in enumerate(pending_conversations):
                if remaining_blocks <= 0:
                    next_round.extend(pending_conversations[position:])
                    break
                prior_message_to = (
                    self._db.query(func.max(ConversationSummary.message_to))
                    .filter(
                        ConversationSummary.conversation_id == conversation.id,
                        ConversationSummary.user_id == conversation.user_id,
                    )
                    .scalar()
                ) or 0
                try:
                    summary = await self.index_conversation(conversation.id, conversation.user_id)
                except Exception as exc:
                    self._db.rollback()
                    logger.warning(
                        "Conversation indexing failed for conversation %d: %s",
                        conversation.id,
                        exc,
                    )
                    failed.append((conversation.id, str(exc)))
                    continue
                if summary is None or summary.message_from <= prior_message_to:
                    continue
                indexed.append(summary)
                remaining_blocks -= 1
                next_round.append(conversation)

            # Log failed conversations for monitoring/alerting
            if failed:
                logger.warning(
                    "Conversation backfill batch completed with %d failures out of %d attempts",
                    len(failed), len(failed) + len(indexed)
                )
                for conv_id, error in failed:
                    logger.warning("  Failed conversation %d: %s", conv_id, error)
            pending_conversations = next_round

        repair_query = self._db.query(ConversationSummary).filter(ConversationSummary.embedding_id.is_(None))
        if user_id is not None:
            repair_query = repair_query.filter(ConversationSummary.user_id == user_id)
        for summary in repair_query.limit(limit).all():
            await self._embed_summary(summary)

        ltm_query = self._db.query(LongTermMemory).filter(
            LongTermMemory.is_active.is_(True),
            LongTermMemory.embedding_id.is_(None),
        )
        if user_id is not None:
            ltm_query = ltm_query.filter(LongTermMemory.user_id == user_id)
        for memory in ltm_query.limit(limit).all():
            await self._embed_long_term_memory(memory)

        try:
            for summary in indexed:
                self._db.refresh(summary)
        except Exception:
            self._db.rollback()
            raise
        return indexed

    async def _embed_summary(self, summary: ConversationSummary) -> bool:
        try:
            embedding_service = self._embedding_service or get_embedding_service()
            vector_db = self._vector_db
            if vector_db is None:
                vector_db = await asyncio.to_thread(get_vector_db)
            vector = await asyncio.to_thread(
                embedding_service.embed_strict,
                f"{summary.title}\n{summary.summary}",
            )
            point_id = summary_point_id(summary.id)
            payload = {
                "user_id": summary.user_id,
                "conversation_id": summary.conversation_id,
                "summary_id": summary.id,
                "topics": summary.topics or [],
                "created_at": summary.created_at.isoformat() if summary.created_at else None,
            }
            succeeded = await asyncio.to_thread(
                vector_db.upsert,
                CONVERSATION_COLLECTION,
                [{"id": point_id, "vector": vector, "payload": payload}],
            )
            if succeeded is not True:
                logger.warning("Qdrant did not confirm conversation summary %d", summary.id)
                self._db.rollback()
                return False
            summary.embedding_id = str(point_id)
            self._db.commit()
            return True
        except Exception as exc:
            self._db.rollback()
            logger.warning("Conversation summary %d embedding failed: %s", summary.id, exc)
            return False

    async def _embed_long_term_memory(self, memory: LongTermMemory) -> bool:
        try:
            from backend.app.services.memory.retrieval import MEMORY_COLLECTION, memory_point_id

            embedding_service = self._embedding_service or get_embedding_service()
            vector_db = self._vector_db
            if vector_db is None:
                vector_db = await asyncio.to_thread(get_vector_db)
            vector = await asyncio.to_thread(
                embedding_service.embed_strict,
                f"{memory.title}\n{memory.content}",
            )
            point_id = memory_point_id(memory.id)
            payload = {
                "user_id": memory.user_id,
                "memory_id": memory.id,
                "category": memory.category,
                "confidence": memory.confidence,
                "created_at": memory.created_at.isoformat() if memory.created_at else None,
            }
            succeeded = await asyncio.to_thread(
                vector_db.upsert,
                MEMORY_COLLECTION,
                [{"id": point_id, "vector": vector, "payload": payload}],
            )
            if succeeded is not True:
                self._db.rollback()
                return False
            memory.embedding_id = str(point_id)
            self._db.commit()
            return True
        except Exception as exc:
            self._db.rollback()
            logger.warning("Memory %d embedding repair failed: %s", memory.id, exc)
            return False

    def _first_complete_assistant(
        self,
        *,
        conversation_id: int,
        user_id: int,
        after_id: int,
    ) -> ConversationMessage | None:
        """Return the first assistant message completing a post-cutoff user turn."""
        assistant_message = aliased(ConversationMessage)
        user_message = aliased(ConversationMessage)
        statement = (
            select(assistant_message)
            .join(Conversation, Conversation.id == assistant_message.conversation_id)
            .where(
                assistant_message.conversation_id == conversation_id,
                Conversation.user_id == user_id,
                assistant_message.role == "assistant",
                assistant_message.id > after_id,
                exists(
                    select(1).where(
                        user_message.conversation_id == assistant_message.conversation_id,
                        user_message.role == "user",
                        user_message.id > after_id,
                        user_message.id < assistant_message.id,
                    )
                ),
            )
            .order_by(assistant_message.id)
            .limit(1)
        )
        return self._db.execute(statement).scalar_one_or_none()

    def _complete_turn_tail(
        self,
        *,
        complete_assistant: ConversationMessage,
        conversation_id: int,
        user_id: int,
        after_id: int,
    ) -> list[ConversationMessage]:
        """Return the bounded tail of the first complete post-cutoff turn."""
        head_size = (MAX_SUMMARY_MESSAGES + 1) // 2
        tail_size = MAX_SUMMARY_MESSAGES - head_size
        if tail_size <= 0:
            return [complete_assistant]

        turn_start_id = (
            self._db.query(func.min(ConversationMessage.id))
            .join(Conversation, Conversation.id == ConversationMessage.conversation_id)
            .filter(
                ConversationMessage.conversation_id == conversation_id,
                Conversation.user_id == user_id,
                ConversationMessage.role == "user",
                ConversationMessage.id > after_id,
                ConversationMessage.id < complete_assistant.id,
            )
            .scalar()
        )
        if turn_start_id is None:
            return [complete_assistant]

        tail = (
            self._db.query(ConversationMessage)
            .join(Conversation, Conversation.id == ConversationMessage.conversation_id)
            .filter(
                ConversationMessage.conversation_id == conversation_id,
                Conversation.user_id == user_id,
                ConversationMessage.id >= turn_start_id,
                ConversationMessage.id <= complete_assistant.id,
            )
            .order_by(ConversationMessage.id.desc())
            .limit(tail_size)
            .all()
        )
        tail.reverse()
        return tail

    @classmethod
    def _select_message_block(
        cls,
        messages: list[ConversationMessage],
    ) -> list[SummaryMessageLike]:
        """Keep bounded, complete user/assistant turns only."""
        turns: list[list[ConversationMessage]] = []
        pending_users: list[ConversationMessage] = []
        for message in messages:
            if message.role == "user":
                pending_users.append(message)
                continue
            if message.role == "assistant" and pending_users:
                turns.append([*pending_users, message])
                pending_users = []
                continue
            pending_users = []

        block: list[SummaryMessageLike] = []
        used_tokens = 0
        for turn in turns:
            if len(block) + len(turn) > MAX_SUMMARY_MESSAGES:
                if block:
                    break
                bounded_turn = cls._bound_turn(turn)
                block.extend(bounded_turn)
                used_tokens = sum(cls._message_tokens(message) for message in bounded_turn)
                continue
            turn_tokens = sum(cls._message_tokens(message) for message in turn)
            if block and used_tokens + turn_tokens > MAX_SUMMARY_INPUT_TOKENS:
                break
            if not block and turn_tokens > MAX_SUMMARY_INPUT_TOKENS:
                bounded_turn = cls._bound_turn(turn)
                block.extend(bounded_turn)
                used_tokens = sum(cls._message_tokens(message) for message in bounded_turn)
                continue
            block.extend(turn)
            used_tokens += turn_tokens
        return block

    @staticmethod
    def _message_tokens(message: SummaryMessageLike) -> int:
        from backend.app.agents.token_counter import count_tokens

        return count_tokens(message.content)

    @classmethod
    def _bound_turn(
        cls,
        turn: list[ConversationMessage],
    ) -> list[SummaryMessageLike]:
        """Clip one oversized complete turn to fixed message and token bounds."""
        if not turn:
            return []
        if len(turn) > MAX_SUMMARY_MESSAGES:
            head_size = (MAX_SUMMARY_MESSAGES + 1) // 2
            tail_size = MAX_SUMMARY_MESSAGES - head_size
            selected = turn[:head_size]
            if tail_size:
                selected.extend(turn[-tail_size:])
        else:
            selected = turn

        per_message = max(1, MAX_SUMMARY_INPUT_TOKENS // len(selected))
        budgets = [per_message] * len(selected)
        budgets[-1] = max(0, MAX_SUMMARY_INPUT_TOKENS - per_message * (len(selected) - 1))
        return [
            _BoundedSummaryMessage(
                id=message.id,
                role=message.role,
                content=cls._truncate_text_to_tokens(message.content, budget),
            )
            for message, budget in zip(selected, budgets, strict=True)
        ]

    @staticmethod
    def _truncate_text_to_tokens(text: str, max_tokens: int) -> str:
        """Return the longest deterministic prefix within ``max_tokens``."""
        from backend.app.agents.token_counter import count_tokens

        if max_tokens <= 0:
            return ""
        if count_tokens(text) <= max_tokens:
            return text
        low = 0
        high = len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if count_tokens(text[:middle]) <= max_tokens:
                low = middle
            else:
                high = middle - 1
        return text[:low].rstrip()

    @staticmethod
    def _validate_summary(
        payload: Any,
        messages: list[SummaryMessageLike],
    ) -> tuple[str, str, list[str]]:
        from backend.app.agents.token_counter import count_tokens

        if not isinstance(payload, dict):
            return ConversationIndexer._fallback_summary(messages)
        if set(payload) != {"title", "summary", "topics"}:
            return ConversationIndexer._fallback_summary(messages)
        raw_title = payload["title"]
        raw_summary = payload["summary"]
        raw_topics = payload["topics"]
        if not isinstance(raw_title, str) or not isinstance(raw_summary, str):
            return ConversationIndexer._fallback_summary(messages)
        if not isinstance(raw_topics, list) or any(not isinstance(topic, str) for topic in raw_topics):
            return ConversationIndexer._fallback_summary(messages)

        title = " ".join(raw_title.split())[:255]
        summary = " ".join(raw_summary.split())
        topics: list[str] = []
        for topic in raw_topics:
            normalized = " ".join(topic.split())[:64]
            if normalized and normalized not in topics:
                topics.append(normalized)
        topics = topics[:5]

        if not title or not summary:
            return ConversationIndexer._fallback_summary(messages)
        if count_tokens(summary) > MAX_SUMMARY_TOKENS:
            summary = ConversationIndexer._truncate_text_to_tokens(summary, MAX_SUMMARY_TOKENS)
        return title, summary, topics

    @staticmethod
    def _fallback_summary(
        messages: list[SummaryMessageLike],
    ) -> tuple[str, str, list[str]]:
        user_messages = [message for message in messages if message.role == "user" and message.content.strip()]
        source_messages = user_messages or [message for message in messages if message.content.strip()]
        source_text = " ".join(" ".join(message.content.split()) for message in source_messages).strip()
        summary = ConversationIndexer._truncate_text_to_tokens(
            source_text,
            MAX_SUMMARY_TOKENS,
        )
        if not summary:
            summary = "Conversation summary"
        title_source = " ".join(source_messages[0].content.split()) if source_messages else ""
        title = title_source[:255] or "Conversation summary"
        return title, summary, []

    @staticmethod
    async def _summarize_with_llm(
        messages: list[SummaryMessageLike],
    ) -> dict[str, Any]:
        from backend.app.services.intelligence.llm.manager import llm_manager
        from backend.app.services.intelligence.llm.provider import LLMMessage

        # Summarize what the USER said. The assistant's turns are excluded on
        # purpose: a past reply (especially a wrong one, like "I cannot access
        # real-time data") was being injected back as context and taught the
        # model to repeat the same refusal.
        user_messages = [message for message in messages if message.role == "user" and message.content.strip()]
        source = user_messages or list(messages)
        conversation_text = "\n".join(f"user: {message.content}" for message in source)
        try:
            result = await llm_manager.chat(
                [
                    LLMMessage(
                        role="system",
                        content=(
                            "Summarize what the USER said in this conversation, for future "
                            "cross-chat recall of the user's topics and requests. "
                            "Only the user's own words are shown. "
                            "Do NOT include the assistant's replies, guesses or conclusions. "
                            "Return raw JSON only matching this strict schema:\n"
                            f"{json.dumps(SUMMARY_RESPONSE_SCHEMA, indent=2, sort_keys=True)}\n"
                            "Summary must be one paragraph under 300 tokens. "
                            "Topics must be an array of at most five strings."
                        ),
                    ),
                    LLMMessage(role="user", content=conversation_text),
                ],
                max_tokens=MAX_SUMMARY_TOKENS,
                temperature=0.2,
            )
            raw = result.content.strip()
            raw = re.sub(r"^```(?:json)?\s*", "", raw)
            raw = re.sub(r"\s*```$", "", raw)
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError("Summary response must be a JSON object")
            return payload
        except Exception as exc:
            logger.warning("Conversation summarization degraded: %s", exc)
            title, summary, topics = ConversationIndexer._fallback_summary(messages)
            return {"title": title, "summary": summary, "topics": topics}
