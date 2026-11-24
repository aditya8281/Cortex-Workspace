"""Pluggable providers for the Memory Context Protocol."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from backend.app.agents.token_counter import count_tokens
from backend.app.models.awareness.repo_index import RepoIndex
from backend.app.models.interaction.user import User
from backend.app.models.memory.episodic import EpisodicMemory
from backend.app.models.memory.long_term_memory import LongTermMemory
from backend.app.models.memory.semantic import SemanticMemory
from backend.app.models.memory.user_preference import UserPreference
from backend.app.services.memory.long_term import USAGE_REINFORCEMENT_INCREMENT
from backend.app.services.memory.protocol import AssembledContext, ContextBlock, ContextRequest
from backend.app.services.memory.retrieval import CONVERSATION_RESULT_LIMIT, MemoryRetriever

logger = logging.getLogger(__name__)

PROVIDER_PRIORITIES: dict[str, int] = {
    # Lower priority renders earlier. The user's own statements come last so
    # they sit closest to the question — retrieved documents kept overriding
    # what the user had actually told the agent.
    "rag": 10,
    "past_conversations": 20,
    "profile": 30,
    # The most specific statement about the user (a named preference) sits
    # closest to the question; vague episode summaries come before it.
    "memories": 40,
    "preferences": 50,
}

# Words too common to signal that a preference is relevant.
_PREFERENCE_QUERY_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "what",
    "which",
    "when",
    "where",
    "who",
    "how",
    "why",
    "did",
    "does",
    "do",
    "are",
    "was",
    "were",
    "has",
    "have",
    "had",
    "you",
    "your",
    "our",
    "use",
    "used",
    "using",
    "one",
    "any",
    "all",
    "can",
    "would",
    "should",
    "could",
    "tell",
    "know",
    "please",
    "about",
    "from",
    "into",
}

PREFERENCE_PROVIDER_TOKEN_LIMIT = 600
PREFERENCE_PROVIDER_MAX_ROWS = 250

_PREFERENCE_LABELS = {
    "style": "Response style",
    "expertise": "Known expertise",
    "project": "Current project",
    "topic": "Topic of interest",
    "constraint": "Constraint",
}
_PREFERENCE_STYLE_KEY_LABELS = {
    "explanation_depth": "Explanation depth",
    "response_format": "Response format",
    "tone": "Tone",
}
_MEMORY_LABELS = {
    "fact": "KNOWN FACTS",
    "correction": "CORRECTIONS",
    "pattern": "PATTERNS",
    "preference": "PREFERENCES",
    "context": "CONTEXT",
    "personality": "PERSONALITY",
}


@contextmanager
def _provider_session(request: ContextRequest) -> Iterator[Session]:
    """Open and close one provider-owned database session."""
    session = request.session_factory()
    try:
        yield session
    finally:
        session.close()


class ProfileProvider:
    """Render compact profile fields from the authenticated user's row."""

    name = "profile"
    priority = PROVIDER_PRIORITIES["profile"]

    async def provide(self, request: ContextRequest) -> ContextBlock | None:
        return await asyncio.to_thread(self._provide_sync, request)

    def _provide_sync(self, request: ContextRequest) -> ContextBlock | None:
        with _provider_session(request) as session:
            user = session.get(User, request.user_id)
            if user is None:
                return None

            lines: list[str] = []
            if user.full_name:
                lines.append(f"Name: {user.full_name}")
            if user.programming_languages:
                lines.append(f"Languages: {', '.join(map(str, user.programming_languages))}")
            if user.frameworks:
                lines.append(f"Frameworks: {', '.join(map(str, user.frameworks))}")
            if user.current_projects:
                lines.append(f"Projects: {', '.join(map(str, user.current_projects))}")
            if user.contribution_style:
                lines.append(f"Contribution style: {user.contribution_style}")

        if not lines:
            return None
        return ContextBlock(
            provider=self.name,
            title="USER PROFILE",
            text="\n".join(lines),
            tokens=0,
            priority=self.priority,
        )


class PreferencesProvider:
    """Render active learned preferences for one user."""

    name = "preferences"
    priority = PROVIDER_PRIORITIES["preferences"]

    async def provide(self, request: ContextRequest) -> ContextBlock | None:
        return await asyncio.to_thread(self._provide_sync, request)

    @staticmethod
    def _rendered_value(preference: UserPreference) -> str:
        """Render one preference with a compact, readable description."""
        if preference.kind in ("style", "constraint"):
            label = _PREFERENCE_STYLE_KEY_LABELS.get(
                preference.key,
                preference.key.replace("_", " ").capitalize(),
            )
            # The value carries what the constraint actually says. Rendering
            # the label alone left the agent with "Database preference" and
            # no idea which database was meant.
            return f"{label}: {preference.value}"
        return preference.value

    @staticmethod
    def _render_groups(groups: dict[str, list[str]]) -> str:
        """Render grouped preference rows with readable kind headings.

        The groups keep the order they were first populated in, which is the
        relevance order of their most relevant row — so a project-specific
        preference is not buried under a general one.
        """
        sections = [
            f"{_PREFERENCE_LABELS.get(kind, kind.title())}\n" + "\n".join(f"- {value}" for value in values)
            for kind, values in groups.items()
        ]
        return "\n\n".join(sections)

    def _provide_sync(self, request: ContextRequest) -> ContextBlock | None:
        with _provider_session(request) as session:
            preferences = (
                session.query(UserPreference)
                .filter(
                    UserPreference.user_id == request.user_id,
                    UserPreference.is_active.is_(True),
                )
                .order_by(
                    UserPreference.confidence.desc(),
                    UserPreference.last_seen_at.desc(),
                    UserPreference.id.asc(),
                )
                .limit(PREFERENCE_PROVIDER_MAX_ROWS)
                .all()
            )

        # Rank by how well each preference matches what was just asked. A
        # project-specific preference ("the Orion project uses CockroachDB")
        # must outrank a general one ("for all work I prefer PostgreSQL"),
        # otherwise the agent answers with the general rule.
        query_tokens = {
            token
            for token in re.findall(r"[a-z0-9]{3,}", (request.user_message or "").casefold())
            if token not in _PREFERENCE_QUERY_STOPWORDS
        }

        # How often each word appears across the user's preferences. A rare
        # word ("orion") identifies one specific preference; a common one
        # ("database") does not.
        _token_frequency: dict[str, int] = {}
        for _p in preferences:
            for _t in set(re.findall(r"[a-z0-9]{3,}", f"{_p.key} {_p.value}".casefold())):
                _token_frequency[_t] = _token_frequency.get(_t, 0) + 1

        def _relevance(preference: UserPreference) -> tuple[float, float, float]:
            if not query_tokens:
                return (
                    0.0,
                    preference.confidence,
                    preference.last_seen_at.timestamp() if preference.last_seen_at else 0.0,
                )
            text = f"{preference.key} {preference.value}".casefold()
            tokens = set(re.findall(r"[a-z0-9]{3,}", text))
            # Weight by rarity so the project-specific answer outranks the
            # general rule ("I prefer PostgreSQL for all work").
            score = sum(1.0 / _token_frequency[t] for t in (query_tokens & tokens) if t in _token_frequency)
            seen = preference.last_seen_at.timestamp() if preference.last_seen_at else 0.0
            return (score, preference.confidence, seen)

        preferences = sorted(preferences, key=_relevance, reverse=True)

        # Only inject preferences that bear on the question, plus the
        # response-style ones (those apply to every answer). Injecting all of
        # them made the agent bring up unrelated topics — "roses" while the
        # user asked for the capital of Portugal.
        if query_tokens:
            relevant = [p for p in preferences if _relevance(p)[0] > 0 or p.kind == "style"]
            preferences = relevant or [p for p in preferences if p.kind == "style"]

        selected: list[tuple[UserPreference, str]] = []
        groups: dict[str, list[str]] = {}
        estimated_tokens = 0
        for preference in preferences:
            rendered = self._rendered_value(preference)
            line_cost = count_tokens(f"- {rendered}\n")
            heading_cost = 0
            separator_cost = 0
            if preference.kind not in groups:
                heading = _PREFERENCE_LABELS.get(preference.kind, preference.kind.title())
                heading_cost = count_tokens(f"{heading}\n")
                if groups:
                    separator_cost = count_tokens("\n\n")
            additional_cost = line_cost + heading_cost + separator_cost
            if estimated_tokens + additional_cost > PREFERENCE_PROVIDER_TOKEN_LIMIT:
                continue
            groups.setdefault(preference.kind, []).append(rendered)
            selected.append((preference, rendered))
            estimated_tokens += additional_cost

        if not selected:
            return None

        text = self._render_groups(groups)
        while selected and count_tokens(text) > PREFERENCE_PROVIDER_TOKEN_LIMIT:
            _preference, _rendered = selected.pop()
            kind = _preference.kind
            groups[kind].pop()
            if not groups[kind]:
                del groups[kind]
            text = self._render_groups(groups)

        if not selected:
            return None

        items = [
            {
                "id": preference.id,
                "kind": preference.kind,
                "key": preference.key,
                "value": preference.value,
                "confidence": preference.confidence,
                "text": rendered,
            }
            for preference, rendered in selected
        ]
        return ContextBlock(
            provider=self.name,
            title="USER PREFERENCES",
            text=text,
            tokens=0,
            priority=self.priority,
            items=items,
        )


class MemoriesProvider:
    """Render hybrid-ranked memories and expose retained citation metadata."""

    name = "memories"
    priority = PROVIDER_PRIORITIES["memories"]

    def __init__(
        self,
        retriever_factory: Callable[[Session], MemoryRetriever] = MemoryRetriever,
    ) -> None:
        self._retriever_factory = retriever_factory

    async def provide(self, request: ContextRequest) -> ContextBlock | None:
        return await asyncio.to_thread(self._provide_sync, request)

    def _provide_sync(self, request: ContextRequest) -> ContextBlock | None:
        with _provider_session(request) as session:
            memories = self._retriever_factory(session).recall(
                user_id=request.user_id,
                query=request.user_message,
                limit=12,
            )

        if not memories:
            return None

        grouped: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for memory in memories:
            title = memory.title.strip()
            content = memory.content.strip()
            rendered = f"{title}: {content}" if title and content and title != content else (content or title)
            if not rendered:
                continue
            item = {
                "memory_type": memory.memory_type,
                "memory_id": memory.memory_id,
                "category": memory.category,
                "score": memory.score,
                "title": memory.title,
                "text": rendered,
            }
            grouped.setdefault(memory.category.casefold(), []).append((rendered, item))

        if not grouped:
            return None

        categories = [
            category
            for category in ("fact", "correction", "pattern", "preference", "context", "personality")
            if category in grouped
        ]
        categories.extend(category for category in grouped if category not in _MEMORY_LABELS)

        sections = []
        items: list[dict[str, Any]] = []
        # The same statement can be stored in two categories. Render it once —
        # in the first category, so a plain fact wins over a correction — and
        # reinforce it once.
        seen_rendered: set[str] = set()
        for category in categories:
            values: list[tuple[str, dict[str, Any]]] = []
            for rendered, item in grouped[category]:
                key = rendered.casefold()
                if key in seen_rendered:
                    continue
                seen_rendered.add(key)
                values.append((rendered, item))
            if not values:
                continue
            sections.append(
                f"{_MEMORY_LABELS.get(category, category.upper())}\n"
                + "\n".join(f"- {rendered}" for rendered, _ in values)
            )
            items.extend(item for _, item in values)

        return ContextBlock(
            provider=self.name,
            title="RELEVANT MEMORIES",
            text="\n\n".join(sections),
            tokens=0,
            priority=self.priority,
            items=items,
        )


class PastConversationsProvider:
    """Render summaries from earlier conversations, excluding the current chat."""

    name = "past_conversations"
    priority = PROVIDER_PRIORITIES["past_conversations"]

    def __init__(
        self,
        retriever_factory: Callable[[Session], MemoryRetriever] = MemoryRetriever,
    ) -> None:
        self._retriever_factory = retriever_factory

    async def provide(self, request: ContextRequest) -> ContextBlock | None:
        return await asyncio.to_thread(self._provide_sync, request)

    def _provide_sync(self, request: ContextRequest) -> ContextBlock | None:
        current_conversation_id = request.conversation_id
        if current_conversation_id is None:
            return None
        try:
            with _provider_session(request) as session:
                conversations = self._retriever_factory(session).recall_conversations(
                    user_id=request.user_id,
                    query=request.user_message,
                    current_conversation_id=current_conversation_id,
                    limit=CONVERSATION_RESULT_LIMIT,
                )
        except Exception as exc:
            logger.warning(
                "Past conversation recall degraded for user %d: %s",
                request.user_id,
                exc,
            )
            return None

        if not conversations:
            return None
        conversations = conversations[:CONVERSATION_RESULT_LIMIT]

        lines: list[str] = []
        items: list[dict[str, Any]] = []
        for conversation in conversations:
            date = conversation.created_at.isoformat() if conversation.created_at else ""
            rendered = f"{conversation.title} ({date}): {conversation.summary}"
            lines.append(f"- {rendered}")
            items.append(
                {
                    "summary_id": conversation.summary_id,
                    "conversation_id": conversation.conversation_id,
                    "date": date,
                    "title": conversation.title,
                    "score": conversation.score,
                    "text": rendered,
                }
            )

        return ContextBlock(
            provider=self.name,
            title="PAST CONVERSATIONS (earlier sessions)",
            text="\n".join(lines),
            tokens=0,
            priority=self.priority,
            items=items,
        )


class RagProvider:
    """Wrap the existing repository RAG pipeline behind the protocol."""

    name = "rag"
    priority = PROVIDER_PRIORITIES["rag"]

    def __init__(self, rag_factory: Callable[[Session], Any] | None = None) -> None:
        self._rag_factory = rag_factory

    async def provide(self, request: ContextRequest) -> ContextBlock | None:
        return await asyncio.to_thread(self._provide_sync, request)

    def _provide_sync(self, request: ContextRequest) -> ContextBlock | None:
        with _provider_session(request) as session:
            if request.repo_id is not None:
                repository = session.get(RepoIndex, request.repo_id)
                if repository is None or repository.user_id != request.user_id:
                    return None
                repo_ids = [request.repo_id]
            else:
                repo_ids = [
                    repo_id
                    for (repo_id,) in session.query(RepoIndex.id)
                    .filter(RepoIndex.user_id == request.user_id)
                    .order_by(RepoIndex.id)
                    .all()
                ]
                if not repo_ids:
                    return None

            if self._rag_factory is None:
                from backend.app.services.intelligence.rag_pipeline import get_rag_pipeline

                rag = get_rag_pipeline(session)
            else:
                rag = self._rag_factory(session)

            if request.repo_id is not None:
                context = rag.retrieve_context(
                    request.user_message,
                    repo_id=request.repo_id,
                    user_id=request.user_id,
                )
            else:
                context = rag.retrieve_context(
                    request.user_message,
                    repo_ids=repo_ids,
                    user_id=request.user_id,
                )

        if not context.formatted_context:
            return None
        items = [
            {
                "citation_index": index,
                "file_path": result.file_path,
                "score": result.score,
                "text": result.content[:300],
            }
            for index, result in enumerate(context.results, start=1)
        ]
        text = f"{context.formatted_context}\n\nCite sources using [1], [2], etc. when referencing specific files."

        # When the user has stated something themselves, the files are
        # background only. Pushing the model to cite them made it answer a
        # personal question from a document ("Database: PostgreSQL" in a
        # manual) instead of from what the user actually said.
        if request.user_message:
            _memory_words = {
                w
                for w in re.findall(r"[a-z0-9]{4,}", request.user_message.casefold())
                if w not in _PREFERENCE_QUERY_STOPWORDS
            }
            if _memory_words and _memory_words & set(re.findall(r"[a-z0-9]{4,}", text.casefold())):
                text = text.replace(
                    "\n\nCite sources using [1], [2], etc. when referencing specific files.",
                    "\n\nThese files are background material. If the user stated "
                    "something themselves, answer with what they said.",
                )
        return ContextBlock(
            provider=self.name,
            title="CODEBASE CONTEXT",
            text=text,
            tokens=0,
            priority=self.priority,
            items=items,
        )


class ProviderRegistry:
    """Own provider instances, priorities, and purpose-specific selection."""

    def __init__(self, providers: Sequence[Any]) -> None:
        self._providers = tuple(providers)

    @property
    def providers(self) -> tuple[Any, ...]:
        return self._providers

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(provider.name for provider in self._providers)

    @property
    def priorities(self) -> dict[str, int]:
        return {provider.name: provider.priority for provider in self._providers}

    def for_purpose(self, purpose: str) -> tuple[Any, ...]:
        if purpose == "chat":
            return self._providers
        if purpose == "agent":
            allowed = {"profile", "preferences", "memories"}
            return tuple(provider for provider in self._providers if provider.name in allowed)
        raise ValueError(f"Unsupported context purpose: {purpose}")


def build_default_providers(purpose: str = "chat") -> tuple[Any, ...]:
    """Build protocol providers selected for one LLM purpose."""
    all_providers = (
        ProfileProvider(),
        PreferencesProvider(),
        MemoriesProvider(),
        PastConversationsProvider(),
        RagProvider(),
    )
    return ProviderRegistry(all_providers).for_purpose(purpose)


def _reinforce_memory(
    session: Session,
    memory_type: str,
    memory_id: int,
    user_id: int,
    now: datetime,
) -> bool:
    """Reinforce one user-owned memory row, returning whether it was updated."""
    if memory_type == "long_term":
        memory = (
            session.query(LongTermMemory)
            .filter(
                LongTermMemory.id == memory_id,
                LongTermMemory.user_id == user_id,
                LongTermMemory.is_active.is_(True),
            )
            .first()
        )
        if memory is None:
            return False
        memory.access_count = (memory.access_count or 0) + 1
        memory.confidence = min(1.0, float(memory.confidence or 0.0) + USAGE_REINFORCEMENT_INCREMENT)
        memory.last_accessed_at = now
        return True

    if memory_type == "semantic":
        semantic_memory = (
            session.query(SemanticMemory)
            .filter(SemanticMemory.id == memory_id, SemanticMemory.user_id == user_id)
            .first()
        )
        if semantic_memory is None:
            return False
        semantic_memory.access_count = (semantic_memory.access_count or 0) + 1
        semantic_memory.confidence = min(1.0, float(semantic_memory.confidence or 0.0) + USAGE_REINFORCEMENT_INCREMENT)
        semantic_memory.last_accessed = now
        return True

    if memory_type == "episodic":
        episodic_memory = (
            session.query(EpisodicMemory)
            .filter(EpisodicMemory.id == memory_id, EpisodicMemory.user_id == user_id)
            .first()
        )
        if episodic_memory is None:
            return False
        episodic_memory.access_count = (episodic_memory.access_count or 0) + 1
        episodic_memory.confidence = min(1.0, float(episodic_memory.confidence or 0.0) + USAGE_REINFORCEMENT_INCREMENT)
        episodic_memory.last_accessed = now
        return True

    return False


def record_retained_memory_usage(
    assembled: AssembledContext,
    session_factory: Callable[[], Session],
    user_id: int,
) -> int:
    """Reinforce only memory items retained in the final assembled prompt."""
    retained: list[dict[str, Any]] = []
    for block in assembled.blocks:
        if block.provider != "memories":
            continue
        retained.extend(block.items)

    if not retained:
        return 0

    session = session_factory()
    updated = 0
    try:
        seen: set[tuple[str, int]] = set()
        now = datetime.now(timezone.utc)
        for item in retained:
            memory_type = str(item.get("memory_type", ""))
            memory_id = item.get("memory_id")
            if not isinstance(memory_id, int):
                continue
            key = (memory_type, memory_id)
            if key in seen:
                continue
            seen.add(key)
            if _reinforce_memory(session, memory_type, memory_id, user_id, now):
                updated += 1
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    return updated
