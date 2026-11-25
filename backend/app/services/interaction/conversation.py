from __future__ import annotations

import builtins
import logging
from copy import copy
from typing import TYPE_CHECKING

from sqlalchemy.orm import Query, Session

if TYPE_CHECKING:
    from backend.app.services.storage.user_workspace import UserWorkspace

logger = logging.getLogger(__name__)

from backend.app.models.interaction.conversation import Conversation, ConversationMessage

# Context window: max tokens to keep in history.
# LLM_CONTEXT_SIZE defaults to 8192. With system prompt (~2-3k),
# tool results, and generation budget, 14k is a safe cap.
# The caller also applies its own model-aware limit.
MAX_CONTEXT_TOKENS = 14000


def estimate_tokens(text: str) -> int:
    """Approximate token count from text length (uses tiktoken when available)."""
    from backend.app.agents.token_counter import count_tokens

    return count_tokens(text)


def _truncate_to_token_budget(text: str, max_tokens: int) -> str:
    """Return the longest prefix fitting an exact token allowance."""
    if max_tokens <= 0 or not text:
        return ""
    if estimate_tokens(text) <= max_tokens:
        return text

    low = 0
    high = len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_tokens(text[:middle]) <= max_tokens:
            low = middle
        else:
            high = middle - 1
    return text[:low].rstrip()


class ConversationService:
    """Dual-write conversation service — DB + filesystem simultaneously.

    When a workspace is provided, all writes go to both DB and filesystem.
    Filesystem is the long-term source of truth; DB is the query index.
    When no workspace is provided, DB-only mode (backward compat).
    """

    def __init__(self, db: Session, workspace: UserWorkspace | None = None):
        self._db = db
        self._ws = workspace

    @property
    def workspace(self) -> UserWorkspace | None:
        """Expose the filesystem workspace for personality builder and other consumers."""
        return self._ws

    def create(self, user_id: int, title: str = "New Conversation", repo_id: int | None = None) -> Conversation:
        conv = Conversation(user_id=user_id, title=title, repo_id=repo_id)
        self._db.add(conv)
        self._db.commit()
        self._db.refresh(conv)

        # Dual-write: register in filesystem index
        if self._ws:
            try:
                self._ws.conversations.index_entry(
                    conv.id,
                    title=title,
                    repo_id=repo_id,
                )
            except Exception as exc:
                logger.warning("Filesystem index write failed for conv %d: %s", conv.id, exc)

        return conv

    def list(self, user_id: int, limit: int = 50, offset: int = 0) -> list[Conversation]:
        return (
            self._db.query(Conversation)
            .filter(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

    def get(self, conversation_id: int, user_id: int) -> Conversation | None:
        return (
            self._db.query(Conversation)
            .filter(
                Conversation.id == conversation_id,
                Conversation.user_id == user_id,
            )
            .first()
        )

    def add_message(
        self,
        conversation_id: int,
        role: str,
        content: str,
        tokens: int | None = None,
        thinking_content: str | None = None,
    ) -> ConversationMessage:
        if tokens is None:
            tokens = estimate_tokens(content)
        msg = ConversationMessage(
            conversation_id=conversation_id,
            role=role,
            content=content,
            thinking_content=thinking_content,
            tokens=tokens,
        )
        self._db.add(msg)
        conv = self._db.query(Conversation).filter(Conversation.id == conversation_id).first()
        if conv:
            conv.message_count = (conv.message_count or 0) + 1
            conv.total_tokens = (conv.total_tokens or 0) + tokens
        self._db.commit()
        self._db.refresh(msg)

        # Dual-write: append to filesystem JSONL
        if self._ws:
            try:
                self._ws.conversations.append_message(
                    conversation_id,
                    role,
                    content,
                    tokens=tokens,
                    thinking_content=thinking_content,
                )
            except Exception as exc:
                logger.warning("Filesystem message write failed for conv %d: %s", conversation_id, exc)

        return msg

    def _message_query(
        self,
        conversation_id: int,
        user_id: int | None = None,
    ) -> Query[ConversationMessage]:
        """Build a conversation message query with optional owner scoping."""
        query = (
            self._db.query(ConversationMessage)
            .join(Conversation, Conversation.id == ConversationMessage.conversation_id)
            .filter(ConversationMessage.conversation_id == conversation_id)
        )
        if user_id is not None:
            query = query.filter(Conversation.user_id == user_id)
        return query

    def get_messages(
        self,
        conversation_id: int,
        limit: int = 50,
        *,
        user_id: int | None = None,
    ) -> builtins.list[ConversationMessage]:
        """Return newest N messages in chronological order, scoped to one user."""
        if limit <= 0:
            return []
        messages = (
            self._message_query(conversation_id, user_id).order_by(ConversationMessage.id.desc()).limit(limit).all()
        )
        messages.reverse()
        return messages

    def get_context_messages(
        self,
        conversation_id: int,
        max_tokens: int = MAX_CONTEXT_TOKENS,
        *,
        user_id: int | None = None,
    ) -> builtins.list[ConversationMessage]:
        """Return newest user-owned messages fitting token budget, then restore chronology."""
        if max_tokens <= 0:
            return []

        batch_size = 100
        cursor_id: int | None = None
        total = 0
        kept: list[ConversationMessage] = []
        while total < max_tokens:
            query = self._message_query(conversation_id, user_id)
            if cursor_id is not None:
                query = query.filter(ConversationMessage.id < cursor_id)
            rows = query.order_by(ConversationMessage.id.desc()).limit(batch_size).all()
            if not rows:
                break

            for message in rows:
                cursor_id = message.id
                actual_tokens = estimate_tokens(message.content)
                message_tokens = max(message.tokens or 0, actual_tokens)
                if total + message_tokens > max_tokens:
                    if kept:
                        return list(reversed(kept))
                    trimmed = copy(message)
                    trimmed.content = _truncate_to_token_budget(message.content, max_tokens)
                    trimmed.tokens = estimate_tokens(trimmed.content)
                    kept.append(trimmed)
                    total = trimmed.tokens
                    break
                kept.append(message)
                total += message_tokens
            if total >= max_tokens:
                break

        kept.reverse()
        return kept

    def delete(self, conversation_id: int, user_id: int) -> bool:
        conv = self.get(conversation_id, user_id)
        if conv:
            self._db.delete(conv)
            self._db.commit()
            # Dual-write: remove from filesystem
            if self._ws:
                try:
                    self._ws.conversations.delete_conversation(conversation_id)
                except Exception as exc:
                    logger.warning("Filesystem delete failed for conv %d: %s", conversation_id, exc)
            return True
        return False

    def update_title(self, conversation_id: int, title: str) -> None:
        conv = self._db.query(Conversation).filter(Conversation.id == conversation_id).first()
        if conv:
            conv.title = title
            self._db.commit()
        # Dual-write: update filesystem index
        if self._ws:
            try:
                self._ws.conversations.update_index(conversation_id, title=title)
            except Exception as exc:
                logger.warning("Filesystem title update failed for conv %d: %s", conversation_id, exc)

    async def generate_title(self, content: str, model: str | None = None) -> str:
        try:
            from backend.app.services.intelligence.llm.manager import llm_manager
            from backend.app.services.intelligence.llm.provider import LLMMessage

            messages = [
                LLMMessage(
                    role="system",
                    content="Generate a short conversation title (3-5 words) from the user's message. Reply with ONLY the title, no quotes or punctuation.",
                ),
                LLMMessage(role="user", content=content),
            ]
            result = await llm_manager.chat(messages, model=model, max_tokens=20, temperature=0.3)
            title = result.content.strip().strip('"').strip("'")
            if 3 <= len(title) <= 80:
                return title
        except Exception:
            logger.debug("LLM title generation failed, using fallback", exc_info=True)
        return content[:50].strip()
