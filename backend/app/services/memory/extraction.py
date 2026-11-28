"""Background extraction of durable user memories from conversations."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
import unicodedata
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, Literal, cast
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.core.logging import copy_request_id_context, restore_request_id_context
from backend.app.core.vector_db import VectorDB, get_vector_db
from backend.app.models.interaction.conversation import Conversation, ConversationMessage
from backend.app.models.memory.episodic import EpisodicMemory
from backend.app.models.memory.long_term_memory import LongTermMemory
from backend.app.models.memory.user_preference import UserPreference
from backend.app.schemas.memory.preference import PreferenceKind, PreferenceUpsert
from backend.app.services.intelligence.embedding_service import (
    EmbeddingService,
    get_embedding_service,
)
from backend.app.services.memory.preferences import PreferenceLearner, PreferenceService
from backend.app.services.memory.retrieval import MEMORY_COLLECTION, memory_point_id

logger = logging.getLogger(__name__)

MAX_EXTRACTION_MESSAGES = 50
MAX_TITLE_LENGTH = 50
MAX_CONTENT_LENGTH = 200
MAX_PREFERENCE_KEY_LENGTH = 128

# Maximum transcript length for extraction prompt (prevents context stuffing)
MAX_TRANSCRIPT_LENGTH = 8000

# Regex patterns for enhanced PII/sensitive data detection (P1-30)
_SENSITIVE_PATTERNS = [
    # API keys, tokens, secrets
    re.compile(r"\b(?:api[_\s-]?key|apikey|access[_\s-]?token|refresh[_\s-]?token|secret[_\s-]?key|private[_\s-]?key|bearer[_\s-]?token|jwt|auth[_\s-]?token)\s*[:=]\s*[\w\-\.]{20,}", re.IGNORECASE),
    # Base64-encoded secrets (common for tokens)
    re.compile(r"\b[A-Za-z0-9+/]{40,}={0,2}\b"),
    # Credit card numbers (Luhn-validated would be better, but pattern match for now)
    re.compile(r"\b(?:\d[ -]*?){13,16}\b"),
    # SSN
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    # AWS keys
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    # Generic password/secret assignments
    re.compile(r"\b(?:password|passwd|pwd|secret|api[_\s-]?key)\s*[:=]\s*\S+", re.IGNORECASE),
]

def _sanitize_for_prompt(text: str) -> str:
    """Sanitize text for safe interpolation into LLM prompts (P1-29).

    Removes/neutralizes potential prompt injection attempts:
    - Removes instruction-like patterns
    - Limits length to prevent context stuffing
    - Escapes special delimiters
    """
    if not text:
        return ""

    # Truncate to prevent context stuffing
    if len(text) > MAX_TRANSCRIPT_LENGTH:
        text = text[:MAX_TRANSCRIPT_LENGTH] + "... [truncated]"

    # Neutralize common injection patterns
    # Remove explicit instruction attempts
    injection_patterns = [
        r"(?i)ignore\s+(?:previous|above|all)\s+instructions?",
        r"(?i)forget\s+(?:everything|all|previous)",
        r"(?i)system\s*:\s*",
        r"(?i)assistant\s*:\s*",
        r"(?i)user\s*:\s*",
        r"(?i)role\s*:\s*(?:system|assistant|user)",
        r"(?i)<\s*system\s*>",
        r"(?i)<\s*assistant\s*>",
        r"(?i)<\s*user\s*>",
        r"(?i)\[SYSTEM\]",
        r"(?i)<<SYS>>",
        r"(?i)<\|system\|>",
        r"(?i)<\|user\|>",
        r"(?i)<\|assistant\|>",
    ]
    for pattern in injection_patterns:
        text = re.sub(pattern, "[INJECTION BLOCKED]", text)

    return text


def _contains_sensitive_data(text: str) -> bool:
    """Enhanced PII/sensitive data detection (P1-30).

    Checks for:
    - API keys, tokens, secrets (including base64)
    - Credit card numbers
    - SSN
    - AWS keys
    - Password/secret assignments
    """
    if not text:
        return False
    text_lower = text.lower()

    # Check keyword markers (existing logic)
    for marker in SENSITIVE_MARKERS:
        if marker in text_lower:
            return True

    # Check regex patterns for more sophisticated detection
    return any(pattern.search(text) for pattern in _SENSITIVE_PATTERNS)


# Paraphrases of the same preference land around 0.89-0.96 cosine similarity
# when only the value text is embedded; unrelated preferences sit near 0.46-0.66.
VECTOR_DUPLICATE_THRESHOLD = 0.85
# Topic words shared by two preferences that state different values — the
# signature of a changed preference rather than a new one. Generic wording
# must be excluded: "Prefer PostgreSQL over MySQL" shares "over" with almost
# any sentence and would otherwise supersede unrelated preferences.
PREFERENCE_TOPIC_STOPWORDS = {
    "about",
    "after",
    "again",
    "also",
    "always",
    "another",
    "any",
    "are",
    "because",
    "been",
    "before",
    "being",
    "both",
    "change",
    "changed",
    "changes",
    "day",
    "days",
    "definitely",
    "did",
    "does",
    "doing",
    "done",
    "each",
    "else",
    "even",
    "ever",
    "every",
    "favorite",
    "favourite",
    "feel",
    "feels",
    "first",
    "from",
    "get",
    "gets",
    "getting",
    "give",
    "given",
    "goes",
    "going",
    "gone",
    "good",
    "got",
    "great",
    "has",
    "have",
    "having",
    "here",
    "hers",
    "him",
    "his",
    "how",
    "into",
    "just",
    "keep",
    "keeps",
    "kept",
    "kind",
    "last",
    "later",
    "least",
    "less",
    "like",
    "likes",
    "likely",
    "little",
    "lots",
    "love",
    "loves",
    "made",
    "make",
    "makes",
    "many",
    "maybe",
    "mine",
    "more",
    "most",
    "much",
    "must",
    "need",
    "needs",
    "never",
    "next",
    "none",
    "often",
    "once",
    "only",
    "other",
    "others",
    "ours",
    "over",
    "own",
    "part",
    "prefer",
    "preferred",
    "prefering",
    "prefers",
    "preference",
    "preferences",
    "probably",
    "quite",
    "really",
    "same",
    "says",
    "should",
    "sometimes",
    "sort",
    "still",
    "stuff",
    "take",
    "takes",
    "thing",
    "things",
    "think",
    "thinks",
    "today",
    "tomorrow",
    "tried",
    "tries",
    "type",
    "update",
    "updated",
    "use",
    "used",
    "uses",
    "using",
    "usually",
    "want",
    "wanted",
    "wants",
    "way",
    "ways",
    "week",
    "weeks",
    "were",
    "what",
    "when",
    "where",
    "which",
    "while",
    "will",
    "with",
    "would",
    "yesterday",
    "your",
}
# Statements that describe a hypothetical rather than something real.
CONDITIONAL_MARKERS = (
    "if i ever",
    "if i won",
    "if i had",
    "if i were",
    "if i was",
    "hypothetically",
    "hypothetical",
    "suppose ",
    "imagine ",
    "in theory",
    "one day i might",
    "if someone ",
    "if we ever",
)
# Credentials and secrets must never become long-term memory.
SENSITIVE_MARKERS = (
    "password",
    "passphrase",
    "api key",
    "api_key",
    "apikey",
    "secret key",
    "private key",
    "access token",
    "refresh token",
    "credit card",
    "card number",
    "cvv",
    "ssn",
    "social security",
)
# Words that carry no grounding signal. A record needs at least one
# *distinctive* word from the user's own message; "user", "have" and "work"
# show up in almost any phrasing and would let a hallucination through.
GROUNDING_GENERIC_WORDS = {
    "about",
    "after",
    "also",
    "always",
    "another",
    "because",
    "before",
    "being",
    "both",
    "does",
    "doing",
    "done",
    "even",
    "ever",
    "every",
    "from",
    "gave",
    "give",
    "given",
    "going",
    "gone",
    "good",
    "great",
    "have",
    "having",
    "here",
    "into",
    "just",
    "keep",
    "kept",
    "know",
    "known",
    "like",
    "likes",
    "likely",
    "love",
    "loves",
    "made",
    "make",
    "makes",
    "many",
    "mentioned",
    "much",
    "need",
    "needs",
    "never",
    "next",
    "often",
    "once",
    "only",
    "other",
    "others",
    "over",
    "own",
    "part",
    "prefer",
    "prefers",
    "said",
    "says",
    "same",
    "some",
    "still",
    "stuff",
    "take",
    "takes",
    "tell",
    "told",
    "took",
    "use",
    "used",
    "uses",
    "using",
    "want",
    "wants",
    "was",
    "were",
    "what",
    "when",
    "where",
    "which",
    "will",
    "with",
    "work",
    "working",
    "works",
    "would",
    "your",
}
# Conditional patterns that mark a hypothetical rather than something real.
# The model phrases the same wish many ways ("if I ever won", "if ever wins",
# "were to", "someday"), so match the shape of the clause, not one wording.
CONDITIONAL_PATTERNS = (
    r"\bif\s+(?:i|we|they|he|she|it|there|anyone|someone|one)\b[^.]{0,80}\b(?:would|will|win|won|got|gets|had|were|was|is)\b",
    r"\bif\s+ever\b",
    r"\bwere\s+to\b",
    r"\bsomeday\b",
    r"\bone\s+day\b",
    r"\bhypothetic",
    r"\bin\s+a\s+world\s+where\b",
    r"\bimagine\b",
    r"\bsuppose\b",
    r"\bwhat\s+if\b",
    r"\bif\s+i\s+were\b",
    r"\bif\s+we\s+were\b",
)
REVISION_MARKERS = (
    "actually",
    "changed my mind",
    "change my mind",
    "no longer",
    "not anymore",
    "not any more",
    "used to",
    "instead of",
    "rather than",
    "on reflection",
    "these days",
    "switched to",
    "switch to",
    "moved to",
    "replaced",
    "scratch that",
    "forget i said",
    "i meant",
    "correction",
    "corrections",
    "revised",
    "revise",
)
PREFERENCE_COLLECTION = "cortex_preferences"
EVENT_COLLECTION = "cortex_events"
_VECTOR_POINT_NAMESPACE = UUID("f2a28be7-fd7d-4b66-9d46-42f6107a72bc")

EXTRACTION_SYSTEM_PROMPT = (
    "You are a memory extraction system. Return only a raw JSON array with no markdown, "
    "code fences, prefix, or explanation. Each object must contain exactly five fields: "
    "category, kind, title, content, confidence. "
    "Allowed category values: preference, pattern, correction, fact, context, personality. "
    "Allowed kind values: style, expertise, project, topic, constraint, fact, event. "
    "Use only these category-kind pairs: "
    "preference: style, expertise, project, topic, constraint; "
    "fact: fact, event; "
    "correction: fact; "
    "pattern: fact; "
    "personality: fact; "
    "context: fact, event. "
    "If a statement is about a topic, project, expertise, style or constraint "
    "(for example 'I learn Rust on weekends' or 'roses are my favourite flowers'), "
    "it MUST use category 'preference' with that kind. "
    "Facts describe stable user attributes or context. "
    "Preferences describe desired style, expertise, project, topic, or constraint. "
    "Events describe specific decisions, commitments, milestones, or occurrences. "
    "Stable personal attributes (pets, family, job, location, possessions) are FACTS, "
    "not events. "
    "Title must contain 1 to 50 characters. Content must contain 1 to 200 characters. "
    "Confidence must be between 0 and 1 inclusive. Extract only facts grounded in user messages."
)

_EXTRACTION_TASKS: set[asyncio.Task[Any]] = set()
# Pending extraction per conversation — a newer turn replaces the older one.
_EXTRACTION_BY_CONVERSATION: dict[int, asyncio.Task[Any]] = {}
# The LLM is the bottleneck: one extraction at a time.
_EXTRACTION_SLOT = asyncio.Semaphore(1)
SessionFactory = Callable[[], Session]


def _default_session_factory() -> Session:
    from backend.app.db.session import SessionLocal

    return SessionLocal()


ExtractionCategory = Literal["preference", "pattern", "correction", "fact", "context", "personality"]
ExtractionKind = Literal["style", "expertise", "project", "topic", "constraint", "fact", "event"]
ALLOWED_CATEGORY_KINDS: dict[ExtractionCategory, frozenset[ExtractionKind]] = {
    "preference": frozenset({"style", "expertise", "project", "topic", "constraint"}),
    "fact": frozenset({"fact", "event"}),
    "correction": frozenset({"fact"}),
    "pattern": frozenset({"fact"}),
    "personality": frozenset({"fact"}),
    "context": frozenset({"fact", "event"}),
}


def preference_point_id(preference_id: int) -> UUID:
    """Return deterministic Qdrant-compatible UUID for one preference."""
    return uuid5(_VECTOR_POINT_NAMESPACE, f"preference:{preference_id}")


def event_point_id(event_id: int) -> UUID:
    """Return deterministic Qdrant-compatible UUID for one event."""
    return uuid5(_VECTOR_POINT_NAMESPACE, f"event:{event_id}")


class ExtractionRecord(BaseModel):
    """One strictly validated record returned by the extraction LLM."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)

    category: ExtractionCategory
    kind: ExtractionKind
    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)
    content: str = Field(min_length=1, max_length=MAX_CONTENT_LENGTH)
    confidence: float = Field(ge=0.0, le=1.0)


class MemoryExtractionService:
    """Extract user-scoped memories from one conversation."""

    def __init__(
        self,
        db: Session,
        *,
        embedding_service: EmbeddingService | None = None,
        vector_db: VectorDB | None = None,
    ) -> None:
        self._db = db
        self._embedding_service = embedding_service
        self._vector_db = vector_db

    def _load_messages(self, conversation_id: int, user_id: int) -> list[ConversationMessage]:
        messages = (
            self._db.query(ConversationMessage)
            .join(Conversation, Conversation.id == ConversationMessage.conversation_id)
            .filter(
                ConversationMessage.conversation_id == conversation_id,
                Conversation.user_id == user_id,
            )
            .order_by(ConversationMessage.id.desc())
            .limit(MAX_EXTRACTION_MESSAGES)
            .all()
        )
        messages.reverse()
        return list(messages)

    @staticmethod
    def _coerce_category_kind(category: str, kind: str) -> tuple[str, str] | None:
        """Map a model-emitted category/kind pair onto the allowed vocabulary.

        Models routinely emit a topical kind under a non-preference category
        (for example ``fact`` + ``topic`` or ``fact`` + ``expertise``). Those
        pairs are contradictory under the schema but the statement itself is
        durable, so the topical kind is trusted and the category is corrected
        instead of dropping the memory on the floor.
        """
        topical_kinds = {"style", "expertise", "project", "topic", "constraint"}
        if kind in topical_kinds:
            if category == "preference":
                return category, kind
            return "preference", kind
        if kind == "fact":
            if category in {"fact", "correction", "pattern", "personality"}:
                return category, kind
            if category == "preference":
                return "preference", "topic"
            if category == "context":
                return "context", "fact"
            return None
        if kind == "event":
            if category in {"fact", "context"}:
                return category, kind
            return "context", "event"
        return None

    async def extract(
        self,
        conversation_id: int,
        user_id: int,
        model: str | None = None,
    ) -> list[dict]:
        """Extract memory records for one conversation owner."""
        from backend.app.services.intelligence.llm.manager import llm_manager
        from backend.app.services.intelligence.llm.provider import LLMMessage

        messages = self._load_messages(conversation_id, user_id)
        if not messages:
            return []

        # Only the user's own statements are memory candidates. Assistant
        # replies are context for the model, not things the user revealed.
        user_messages = [message for message in messages if message.role == "user"]
        if not user_messages:
            return []

        # Build transcript and sanitize for prompt injection (P1-29)
        raw_transcript = "\n".join(f"message_id={m.id} role=user content={m.content}" for m in user_messages)
        transcript = _sanitize_for_prompt(raw_transcript)

        # Check for sensitive data in transcript (P1-30)
        if _contains_sensitive_data(raw_transcript):
            logger.warning(
                "Skipping memory extraction for conversation %d: sensitive data detected in transcript",
                conversation_id,
            )
            return []

        extraction_prompt = settings.CORTEX_EXTRACTION_PROMPT.replace("{conversation}", transcript)
        try:
            # Background learning runs while the user chats — keep it on the
            # small model so it does not compete with the reply for the GPU.
            # Order: the user's own pick (Settings → Models), the server
            # default, then whatever the caller asked for.
            background_model = (
                _user_background_model(user_id)
                or (settings.LLM_BACKGROUND_MODEL or "").strip()
                or model
            )
            resolved_model = await llm_manager.resolve_model_id(background_model)
            result = await llm_manager.chat(
                [
                    LLMMessage(role="system", content=EXTRACTION_SYSTEM_PROMPT),
                    LLMMessage(role="user", content=extraction_prompt),
                ],
                model=resolved_model,
                max_tokens=1500,
                temperature=0.3,
            )
            payload = json.loads(result.content)
        except Exception as exc:
            logger.warning(
                "LLM memory extraction failed for conversation %d: %s",
                conversation_id,
                exc,
            )
            return await self._extract_via_heuristics(messages, conversation_id, user_id)
        if not isinstance(payload, list):
            logger.warning(
                "Rejected memory extraction payload for conversation %d: expected a JSON array",
                conversation_id,
            )
            return await self._extract_via_heuristics(messages, conversation_id, user_id)
        records: list[ExtractionRecord] = []
        user_words = self._significant_words("\n".join(message.content for message in user_messages))
        for item in payload:
            try:
                record = ExtractionRecord.model_validate(item)
            except ValidationError as exc:
                logger.warning("Rejected invalid memory extraction record: %s", exc)
                continue
            coerced = self._coerce_category_kind(record.category, record.kind)
            if coerced is None:
                logger.warning(
                    "Rejected unknown category-kind pair: category=%s kind=%s title=%s",
                    record.category,
                    record.kind,
                    record.title,
                )
                continue
            if coerced != (record.category, record.kind):
                logger.info(
                    "Coerced memory extraction pair %s/%s -> %s/%s (%s)",
                    record.category,
                    record.kind,
                    coerced[0],
                    coerced[1],
                    record.title,
                )
                record.category, record.kind = cast(Any, coerced[0]), cast(Any, coerced[1])
            record_words = self._significant_words(record.content)
            overlap = (record_words & user_words) - GROUNDING_GENERIC_WORDS
            if not overlap:
                logger.warning(
                    "Rejected ungrounded memory extraction record '%s' (no distinctive words matched)",
                    record.title,
                )
                continue
            if self._is_conditional(record.content):
                logger.info("Rejected hypothetical memory extraction record '%s'", record.title)
                continue
            if self._is_sensitive(record.content):
                logger.info("Rejected sensitive memory extraction record '%s'", record.title)
                continue
            records.append(record)
        return await self._persist_records(
            records,
            conversation_id,
            user_id,
            revision=self._is_revision(user_messages),
        )

    @staticmethod
    def _is_conditional(content: str) -> bool:
        """True when a statement describes a hypothetical rather than reality."""
        lowered = content.casefold()
        if any(marker in lowered for marker in CONDITIONAL_MARKERS):
            return True
        return any(re.search(pattern, lowered) for pattern in CONDITIONAL_PATTERNS)

    @staticmethod
    def _is_sensitive(content: str) -> bool:
        """True when a statement carries credentials or other secrets."""
        lowered = content.casefold()
        return any(marker in lowered for marker in SENSITIVE_MARKERS)

    async def _extract_via_heuristics(
        self,
        messages: list[ConversationMessage],
        conversation_id: int,
        user_id: int,
    ) -> list[dict]:
        user_messages = [message for message in messages if message.role == "user"]
        if not user_messages:
            return []
        full_text = "\n".join(message.content for message in user_messages)
        stored: list[dict] = []
        conversation_has_ltm = (
            self._db.query(LongTermMemory.id)
            .filter(
                LongTermMemory.user_id == user_id,
                LongTermMemory.source == "conversation",
                LongTermMemory.source_id == conversation_id,
            )
            .first()
            is not None
        )

        async def _store_ltm(category: str, title: str, content: str) -> None:
            if self._is_conditional(content) or self._is_sensitive(content):
                logger.info("Rejected hypothetical/sensitive heuristic memory '%s'", title)
                return
            try:
                stored.extend(
                    await self._store_heuristic_ltm(
                        user_id=user_id,
                        conversation_id=conversation_id,
                        category=category,
                        title=title,
                        content=content,
                    )
                )
            except Exception as exc:
                self._rollback_record_failure(exc)
                logger.error(
                    "Failed to persist memory extraction record '%s' (%s): %s",
                    title,
                    category,
                    exc,
                )

        async def _store_preference(kind: PreferenceKind, key: str, value: str) -> None:
            if not key or not value:
                return
            if self._is_conditional(value) or self._is_sensitive(value):
                logger.info("Rejected hypothetical/sensitive heuristic preference '%s'", key)
                return
            try:
                safe_key = self._truncate_preference_key(key, kind)
                preference = PreferenceService(self._db).upsert(
                    user_id,
                    PreferenceUpsert(
                        kind=kind,
                        key=safe_key,
                        value=value,
                        source="conversation",
                        source_id=conversation_id,
                    ),
                )
                await self._index_preference(preference)
                stored.append(
                    {
                        "id": preference.id,
                        "kind": preference.kind,
                        "key": preference.key,
                    }
                )
            except Exception as exc:
                self._rollback_record_failure(exc)
                logger.error(
                    "Failed to persist memory extraction record '%s' (%s): %s",
                    key,
                    kind,
                    exc,
                )

        # Deterministic Task 8 signals: style, expertise, project, topic, and constraint.
        learner = PreferenceLearner()
        expertise_keys: set[str] = set()
        for message in user_messages:
            for signal in learner.scan(message.content):
                key = signal.key
                value = signal.value
                if signal.kind == "expertise":
                    key, value = self._normalize_expertise_signal(value)
                    expertise_keys.add(key)
                await _store_preference(signal.kind, key, value)

        # Keep a compact expertise fallback when canonical matching missed the signal.
        for stack_match in re.finditer(
            r"\b(?:I|we)\s+use\s+([A-Za-z][A-Za-z0-9+#.-]{1,30})",
            full_text,
            re.IGNORECASE,
        ):
            value = stack_match.group(1).strip()
            key = re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")
            if key and key not in expertise_keys:
                expertise_keys.add(key)
                await _store_preference("expertise", key, value)

        # Generic positive preferences become typed style preferences.
        for preference_match in re.finditer(
            r"I\s+prefer\s+([^.!?\n]{3,80})",
            full_text,
            re.IGNORECASE,
        ):
            value = preference_match.group(1).strip()
            key = re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")
            if key:
                await _store_preference("style", f"preferred_{key}", value)

        # Self-identification facts.
        identity_patterns = [
            (
                r"(?:I'm|I am|my name is|call me)\s+(?:an?\s+)?"
                r"([A-Za-z][^.!?\n]{1,50}?)(?=\s+(?:and|but|because|who|which)\b|[.!?]|$)"
            ),
            r"(?:I work (?:as|at|on)) ([^.!?\n]{2,60})",
            r"(?:I (?:do|make|build|write|design|code)) ([^.!?\n]{2,60})",
        ]
        for pattern in identity_patterns:
            identity_match = re.search(pattern, full_text, re.IGNORECASE)
            if identity_match:
                await _store_ltm(
                    "fact",
                    f"self-identifies: {identity_match.group(1)[:40]}",
                    f'The user said: "{identity_match.group(0).strip()}"',
                )

        # Corrections remain first-class long-term memories.
        correction_patterns = [
            r"(?:actually|no[,.]?(?: I meant| that's wrong)|that's not right|wrong|incorrect)[,.]?\s*([^.!?\n]{5,120})",
            r"(?:I didn't (?:mean|say)|what I (?:meant|said|was trying)) [^.!?\n]{5,120}",
        ]
        for pattern in correction_patterns:
            correction_match = re.search(pattern, full_text, re.IGNORECASE)
            if correction_match:
                await _store_ltm(
                    "correction",
                    f"corrected: {correction_match.group(0)[:45]}",
                    f'The user corrected: "{correction_match.group(0).strip()}"',
                )

        # Decisions, commitments, and milestones become episodic events.
        event_patterns = [
            (r"\b(?:we|I)\s+decided\s+(?:to\s+)?([^.!?\n]{3,120})", "decision"),
            (r"\b(?:we|I)\s+(?:will|plan\s+to|intend\s+to)\s+([^.!?\n]{3,120})", "commitment"),
            (
                r"\b(?:we|I)\s+(?:shipped|released|finished|completed|launched)\s+([^.!?\n]{3,120})",
                "milestone",
            ),
        ]
        for pattern, label in event_patterns:
            event_match = re.search(pattern, full_text, re.IGNORECASE)
            if event_match:
                try:
                    stored.extend(
                        await self._store_heuristic_event(
                            user_id=user_id,
                            conversation_id=conversation_id,
                            title=f"{label}: {event_match.group(1)[:40]}",
                            content=f'The user said: "{event_match.group(0).strip()}"',
                        )
                    )
                except Exception as exc:
                    self._rollback_record_failure(exc)
                    logger.error(
                        "Failed to persist memory extraction record '%s' (event): %s",
                        event_match.group(1)[:40],
                        exc,
                    )

        # Opinions and strong opinions become personality memories.
        opinion_patterns = [
            r"(?:honestly|tbh|imo|in my opinion|I think) (?:that )?([^.!?\n]{5,120})",
            r"(?:X is|Y is) (?:better|worse|faster|slower|easier|harder) than ([^.!?\n]{5,80})",
        ]
        for pattern in opinion_patterns:
            opinion_match = re.search(pattern, full_text, re.IGNORECASE)
            if opinion_match:
                await _store_ltm(
                    "personality",
                    f"opinion: {opinion_match.group(0)[:45]}",
                    f'The user expressed: "{opinion_match.group(0).strip()}"',
                )

        # Emotional signals and conflict markers retain the prior heuristic behavior.
        emotion_map = {
            "frustrated": "pattern",
            "excited": "personality",
            "stuck": "pattern",
            "love this": "personality",
            "hate this": "personality",
            "confused": "pattern",
            "annoyed": "personality",
            "impressed": "personality",
            "pissed off": "personality",
            "livid": "personality",
            "this is great": "personality",
            "this is garbage": "personality",
            "you're wrong": "correction",
            "that's wrong": "correction",
            "bullshit": "personality",
            "no way": "personality",
        }
        lower_text = full_text.casefold()
        for keyword, category in emotion_map.items():
            if keyword not in lower_text:
                continue
            for sentence in re.split(r"[.!?]", full_text):
                if keyword in sentence.casefold():
                    await _store_ltm(
                        category,
                        f"felt {keyword}",
                        f'The user expressed feeling {keyword}: "{sentence.strip()}"',
                    )
                    break

        fight_patterns = [
            (r"(?:you(?:'re| are) (?:wrong|stupid|dumb|full of shit|bullshit|an idiot))", "fight with Cortex"),
            (r"(?:that(?:'s| is) (?:bullshit|stupid|wrong|garbage|trash|nonsense))", "disagreement"),
            (r"(?:I (?:disagree|don't agree|call bullshit))", "disagreement"),
            (r"(?:you (?:don't understand|aren't listening|don't get it))", "frustrated with Cortex"),
            (r"(?:this (?:sucks|is terrible|is awful|is garbage|is broken))", "frustrated with tool"),
            (r"(?:I (?:give up|can't deal|am done))", "gave up on something"),
            (r"(?:sorry|my bad|I was wrong|I apologize)", "apologized"),
            (r"(?:never mind|forget it|whatever|fine)", "dismissed"),
        ]
        for pattern, label in fight_patterns:
            fight_match = re.search(pattern, full_text, re.IGNORECASE)
            if not fight_match:
                continue
            context_sentence = ""
            for sentence in re.split(r"[.!?]", full_text):
                if fight_match.group(0).casefold() in sentence.casefold():
                    context_sentence = sentence.strip()[:150]
                    break
            await _store_ltm(
                "correction",
                f"{label}: {fight_match.group(0)[:40]}",
                f'The user said: "{context_sentence or fight_match.group(0)}"',
            )

        # Preserve the prior emotional-arc heuristic.
        positive_words = sum(
            1
            for word in ("great", "awesome", "love", "nice", "perfect", "thanks", "exactly", "yes")
            if word in lower_text
        )
        negative_words = sum(
            1
            for word in (
                "hate",
                "wrong",
                "stupid",
                "broken",
                "bug",
                "frustrat",
                "annoy",
                "suck",
                "shit",
                "damn",
            )
            if word in lower_text
        )
        if positive_words + negative_words >= 2:
            if negative_words > positive_words * 1.5:
                await _store_ltm(
                    "pattern",
                    f"tense conversation (neg:{negative_words} pos:{positive_words})",
                    (
                        f"Conversation had {negative_words} negative signals vs {positive_words} positive. "
                        "User was likely frustrated."
                    ),
                )
            elif positive_words > negative_words * 1.5:
                await _store_ltm(
                    "personality",
                    f"positive conversation (pos:{positive_words} neg:{negative_words})",
                    (
                        f"Conversation had {positive_words} positive signals vs {negative_words} negative. "
                        "User was likely in a good mood."
                    ),
                )

        # Retain one compact conversation summary per conversation while fallback is active.
        if len(user_messages) >= 2 and not conversation_has_ltm:
            summary_text = " ".join(message.content[:200] for message in user_messages[:5])
            await _store_ltm(
                "pattern",
                f"conversation about: {summary_text[:45]}",
                f"Conversation had {len(user_messages)} user messages. Topics: {summary_text[:195]}",
            )

        return stored

    async def _store_heuristic_ltm(
        self,
        *,
        user_id: int,
        conversation_id: int,
        category: str,
        title: str,
        content: str,
    ) -> list[dict]:
        title = title[:MAX_TITLE_LENGTH]
        content = content[:MAX_CONTENT_LENGTH]
        if not title or not content:
            return []
        normalized = self._normalize_content(content)
        duplicate = next(
            (
                memory
                for memory in self._db.query(LongTermMemory)
                .filter(
                    LongTermMemory.user_id == user_id,
                    LongTermMemory.is_active.is_(True),
                )
                .all()
                if self._normalize_content(memory.content) == normalized
            ),
            None,
        )
        if duplicate is not None:
            duplicate.confidence = min(1.0, duplicate.confidence + 0.15)
            duplicate.access_count += 1
            duplicate.last_accessed_at = datetime.now(timezone.utc)
            duplicate.source = "conversation"
            duplicate.source_id = conversation_id
            self._db.commit()
            self._db.refresh(duplicate)
            return [
                {
                    "id": duplicate.id,
                    "category": duplicate.category,
                    "title": duplicate.title,
                    "updated": True,
                }
            ]
        memory = LongTermMemory(
            user_id=user_id,
            category=category,
            title=title,
            content=content,
            confidence=0.5,
            source="conversation",
            source_id=conversation_id,
            tags=[],
            is_active=True,
        )
        self._db.add(memory)
        self._db.commit()
        self._db.refresh(memory)
        await self._index_long_term_memory(memory)
        return [
            {
                "id": memory.id,
                "category": memory.category,
                "title": memory.title,
            }
        ]

    async def _store_heuristic_event(
        self,
        *,
        user_id: int,
        conversation_id: int,
        title: str,
        content: str,
    ) -> list[dict]:
        if self._is_conditional(content) or self._is_sensitive(content):
            logger.info("Rejected hypothetical/sensitive heuristic event '%s'", title)
            return []
        title = title[:MAX_TITLE_LENGTH]
        content = content[:MAX_CONTENT_LENGTH]
        if not title or not content:
            return []
        normalized = self._normalize_content(content)
        duplicate = next(
            (
                memory
                for memory in self._db.query(EpisodicMemory).filter(EpisodicMemory.user_id == user_id).all()
                if self._normalize_content(memory.content) == normalized
            ),
            None,
        )
        if duplicate is not None:
            duplicate.confidence = min(1.0, duplicate.confidence + 0.15)
            duplicate.access_count += 1
            duplicate.last_accessed = datetime.now(timezone.utc)
            duplicate.context = {
                **(duplicate.context or {}),
                "source": "conversation",
                "source_id": conversation_id,
                "title": title,
                "kind": "event",
            }
            self._db.commit()
            self._db.refresh(duplicate)
            return [
                {
                    "id": duplicate.id,
                    "kind": "event",
                    "title": title,
                    "updated": True,
                }
            ]
        memory = EpisodicMemory(
            user_id=user_id,
            content=content,
            context={
                "source": "conversation",
                "source_id": conversation_id,
                "title": title,
                "kind": "event",
            },
            importance=0.5,
            confidence=0.5,
            access_count=0,
            recency_score=1.0,
        )
        self._db.add(memory)
        self._db.commit()
        self._db.refresh(memory)
        await self._index_event(memory)
        return [
            {
                "id": memory.id,
                "kind": "event",
                "title": title,
            }
        ]

    @staticmethod
    def _significant_words(text: str) -> set[str]:
        return set(re.findall(r"\b[a-z]{4,}\b", text.casefold()))

    async def _persist_records(
        self,
        records: list[ExtractionRecord],
        conversation_id: int,
        user_id: int,
        revision: bool = False,
    ) -> list[dict]:
        stored: list[dict] = []
        for record in records:
            try:
                stored.extend(
                    await self._persist_record_batch(
                        [record],
                        conversation_id=conversation_id,
                        user_id=user_id,
                        revision=revision,
                    )
                )
            except Exception as exc:
                self._rollback_record_failure(exc)
                logger.error(
                    "Failed to persist memory extraction record '%s' (%s/%s): %s",
                    record.title,
                    record.category,
                    record.kind,
                    exc,
                )
        return stored

    async def _persist_record_batch(
        self,
        records: list[ExtractionRecord],
        *,
        conversation_id: int,
        user_id: int,
        revision: bool = False,
    ) -> list[dict]:
        stored: list[dict] = []
        for record in records:
            if record.category == "preference":
                preference_kind = cast(PreferenceKind, record.kind)
                normalized_content = self._normalize_content(record.content)
                preference_duplicate = next(
                    (
                        preference
                        for preference in self._db.query(UserPreference)
                        .filter(
                            UserPreference.user_id == user_id,
                            UserPreference.kind == preference_kind,
                            UserPreference.is_active.is_(True),
                        )
                        .all()
                        if self._normalize_content(preference.value) == normalized_content
                    ),
                    None,
                )
                if preference_duplicate is not None:
                    preference_duplicate.confidence = min(
                        1.0,
                        preference_duplicate.confidence + 0.15,
                    )
                    preference_duplicate.source = "conversation"
                    preference_duplicate.source_id = conversation_id
                    preference_duplicate.last_seen_at = datetime.now(timezone.utc)
                    preference_duplicate.updated_at = datetime.now(timezone.utc)
                    self._db.commit()
                    self._db.refresh(preference_duplicate)
                    stored.append(
                        {
                            "id": preference_duplicate.id,
                            "kind": preference_duplicate.kind,
                            "key": preference_duplicate.key,
                            "updated": True,
                        }
                    )
                    continue
                preference_vector_duplicate = await self._find_preference_vector_duplicate(
                    user_id,
                    record,
                    preference_kind,
                )
                if preference_vector_duplicate is not None:
                    preference_vector_duplicate.confidence = min(
                        1.0,
                        preference_vector_duplicate.confidence + 0.15,
                    )
                    preference_vector_duplicate.source = "conversation"
                    preference_vector_duplicate.source_id = conversation_id
                    preference_vector_duplicate.last_seen_at = datetime.now(timezone.utc)
                    preference_vector_duplicate.updated_at = datetime.now(timezone.utc)
                    # The user restated this preference — keep the newest wording.
                    preference_vector_duplicate.value = record.content
                    self._db.commit()
                    self._db.refresh(preference_vector_duplicate)
                    await self._index_preference(preference_vector_duplicate)
                    stored.append(
                        {
                            "id": preference_vector_duplicate.id,
                            "kind": preference_vector_duplicate.kind,
                            "key": preference_vector_duplicate.key,
                            "updated": True,
                        }
                    )
                    continue
                # A different value for the same topic supersedes the older row,
                # but only when the user actually revised it.
                if revision:
                    contradicting = self._find_contradicting_preference(user_id, record)
                    if contradicting is not None:
                        contradicting.is_active = False
                        contradicting.updated_at = datetime.now(timezone.utc)
                        logger.info(
                            "Superseded preference %d (%s) with new value from conversation %d",
                            contradicting.id,
                            contradicting.key,
                            conversation_id,
                        )
                        await self._delete_preference_vector(contradicting)
                preference = PreferenceService(self._db).upsert(
                    user_id,
                    PreferenceUpsert(
                        kind=preference_kind,
                        key=self._preference_key(record.title, record.content, record.kind),
                        value=record.content,
                        confidence=record.confidence,
                        source="conversation",
                        source_id=conversation_id,
                    ),
                )
                await self._index_preference(preference)
                stored.append(
                    {
                        "id": preference.id,
                        "kind": preference.kind,
                        "key": preference.key,
                    }
                )
                continue
            if record.kind == "event":
                normalized_content = self._normalize_content(record.content)
                event_duplicate = next(
                    (
                        event
                        for event in self._db.query(EpisodicMemory).filter(EpisodicMemory.user_id == user_id).all()
                        if self._normalize_content(event.content) == normalized_content
                    ),
                    None,
                )
                if event_duplicate is not None:
                    event_duplicate.confidence = min(1.0, event_duplicate.confidence + 0.15)
                    event_duplicate.access_count += 1
                    event_duplicate.last_accessed = datetime.now(timezone.utc)
                    event_duplicate.context = {
                        **(event_duplicate.context or {}),
                        "source": "conversation",
                        "source_id": conversation_id,
                        "title": record.title,
                        "kind": "event",
                    }
                    self._db.commit()
                    self._db.refresh(event_duplicate)
                    stored.append(
                        {
                            "id": event_duplicate.id,
                            "kind": "event",
                            "title": record.title,
                            "updated": True,
                        }
                    )
                    continue
                event_vector_duplicate = await self._find_event_vector_duplicate(user_id, record)
                if event_vector_duplicate is not None:
                    event_vector_duplicate.confidence = min(
                        1.0,
                        event_vector_duplicate.confidence + 0.15,
                    )
                    event_vector_duplicate.access_count += 1
                    event_vector_duplicate.last_accessed = datetime.now(timezone.utc)
                    event_vector_duplicate.context = {
                        **(event_vector_duplicate.context or {}),
                        "source": "conversation",
                        "source_id": conversation_id,
                        "title": record.title,
                        "kind": "event",
                    }
                    self._db.commit()
                    self._db.refresh(event_vector_duplicate)
                    stored.append(
                        {
                            "id": event_vector_duplicate.id,
                            "kind": "event",
                            "title": record.title,
                            "updated": True,
                        }
                    )
                    continue
                event_memory = EpisodicMemory(
                    user_id=user_id,
                    content=record.content,
                    context={
                        "source": "conversation",
                        "source_id": conversation_id,
                        "title": record.title,
                        "kind": "event",
                    },
                    importance=record.confidence,
                    confidence=record.confidence,
                    access_count=0,
                    recency_score=1.0,
                )
                self._db.add(event_memory)
                self._db.commit()
                self._db.refresh(event_memory)
                await self._index_event(event_memory)
                stored.append(
                    {
                        "id": event_memory.id,
                        "kind": "event",
                        "title": record.title,
                    }
                )
                continue
            if record.category not in {"fact", "correction", "pattern", "personality", "context"}:
                continue
            ltm_duplicate = next(
                (
                    memory
                    for memory in self._db.query(LongTermMemory)
                    .filter(
                        LongTermMemory.user_id == user_id,
                        LongTermMemory.is_active.is_(True),
                    )
                    .all()
                    if self._normalize_content(memory.content) == self._normalize_content(record.content)
                ),
                None,
            )
            if ltm_duplicate is not None:
                ltm_duplicate.confidence = min(1.0, ltm_duplicate.confidence + 0.15)
                ltm_duplicate.access_count += 1
                ltm_duplicate.last_accessed_at = datetime.now(timezone.utc)
                ltm_duplicate.source = "conversation"
                ltm_duplicate.source_id = conversation_id
                self._db.commit()
                self._db.refresh(ltm_duplicate)
                stored.append(
                    {
                        "id": ltm_duplicate.id,
                        "category": ltm_duplicate.category,
                        "title": ltm_duplicate.title,
                        "updated": True,
                    }
                )
                continue
            ltm_vector_duplicate = await self._find_vector_duplicate(user_id, record)
            if ltm_vector_duplicate is not None:
                ltm_vector_duplicate.confidence = min(
                    1.0,
                    ltm_vector_duplicate.confidence + 0.15,
                )
                ltm_vector_duplicate.access_count += 1
                ltm_vector_duplicate.last_accessed_at = datetime.now(timezone.utc)
                ltm_vector_duplicate.source = "conversation"
                ltm_vector_duplicate.source_id = conversation_id
                self._db.commit()
                self._db.refresh(ltm_vector_duplicate)
                stored.append(
                    {
                        "id": ltm_vector_duplicate.id,
                        "category": ltm_vector_duplicate.category,
                        "title": ltm_vector_duplicate.title,
                        "updated": True,
                    }
                )
                continue
            ltm_memory = LongTermMemory(
                user_id=user_id,
                category=record.category,
                title=record.title,
                content=record.content,
                confidence=record.confidence,
                source="conversation",
                source_id=conversation_id,
                tags=[],
                is_active=True,
            )
            self._db.add(ltm_memory)
            self._db.commit()
            self._db.refresh(ltm_memory)
            await self._index_long_term_memory(ltm_memory)
            stored.append(
                {
                    "id": ltm_memory.id,
                    "category": ltm_memory.category,
                    "title": ltm_memory.title,
                }
            )
        return stored

    async def _index_long_term_memory(self, memory: LongTermMemory) -> bool:
        """Embed and upsert one LTM row without making vector availability fatal."""
        try:
            point_id = memory_point_id(memory.id)
            payload = {
                "user_id": memory.user_id,
                "memory_id": memory.id,
                "category": memory.category,
                "confidence": memory.confidence,
                "created_at": memory.created_at.isoformat() if memory.created_at else None,
            }
            vector = await self._embed_text(f"{memory.title}\n{memory.content}")
            vector_db = await self._get_vector_db()
            succeeded = await asyncio.to_thread(
                vector_db.upsert,
                MEMORY_COLLECTION,
                [{"id": point_id, "vector": vector, "payload": payload}],
            )
        except Exception as exc:
            logger.warning("Memory %d embedding failed: %s", memory.id, exc)
            return False

        if succeeded is not True:
            logger.warning("Qdrant did not confirm memory %d embedding", memory.id)
            return False

        try:
            memory.embedding_id = str(point_id)
            self._db.commit()
            self._db.refresh(memory)
            return True
        except Exception as exc:
            logger.warning("Memory %d embedding ID update failed: %s", memory.id, exc)
            self._rollback_record_failure(exc)
            return False

    async def _find_vector_duplicate(
        self,
        user_id: int,
        record: ExtractionRecord,
    ) -> LongTermMemory | None:
        try:
            hits = await self._search_vectors(
                MEMORY_COLLECTION,
                f"{record.title}\n{record.content}",
                user_id,
            )
        except Exception as exc:
            logger.warning("Memory extraction vector deduplication degraded: %s", exc)
            return None

        for hit in hits:
            score = self._hit_score(hit)
            if score <= VECTOR_DUPLICATE_THRESHOLD:
                continue
            payload = hit.get("payload") or {}
            if payload.get("user_id") != user_id:
                continue
            memory_id = payload.get("memory_id")
            if not isinstance(memory_id, int):
                continue
            memory = (
                self._db.query(LongTermMemory)
                .filter(
                    LongTermMemory.id == memory_id,
                    LongTermMemory.user_id == user_id,
                    LongTermMemory.is_active.is_(True),
                )
                .first()
            )
            if memory is not None:
                return memory
        return None

    async def _find_preference_vector_duplicate(
        self,
        user_id: int,
        record: ExtractionRecord,
        preference_kind: PreferenceKind,
    ) -> UserPreference | None:
        """Find an existing preference that states the same thing.

        The comparison is made on the preference *value* alone. Embedding the
        model's generated key alongside it (``key\\nvalue``) diluted the signal
        so badly that paraphrases of the same preference scored below the
        duplicate threshold and every restatement created a new row.
        """
        try:
            hits = await self._search_vectors(PREFERENCE_COLLECTION, record.content, user_id)
        except Exception as exc:
            logger.warning("Preference vector deduplication degraded: %s", exc)
            return None

        for hit in hits:
            score = self._hit_score(hit)
            if score <= VECTOR_DUPLICATE_THRESHOLD:
                continue
            payload = hit.get("payload") or {}
            if payload.get("user_id") != user_id:
                continue
            if payload.get("entity_type") != "preference":
                continue
            preference_id = payload.get("preference_id")
            if not isinstance(preference_id, int):
                continue
            preference = (
                self._db.query(UserPreference)
                .filter(
                    UserPreference.id == preference_id,
                    UserPreference.user_id == user_id,
                    UserPreference.is_active.is_(True),
                )
                .first()
            )
            if preference is not None:
                return preference
        return None

    def _find_contradicting_preference(
        self,
        user_id: int,
        record: ExtractionRecord,
        exclude: UserPreference | None = None,
    ) -> UserPreference | None:
        """Find a preference about the same topic that states a different value.

        A changed preference ("roses are my favourite" -> "lilies are nicer")
        shares its topic words with the older row but disagrees on the value.
        Such a row must be superseded instead of accumulating beside the new one.
        The candidate sharing the most topic words wins; an ambiguous tie
        supersedes nothing, because wrongly retiring a valid preference is worse
        than leaving a redundant row behind.
        """
        new_topics = self._topic_words(f"{record.title} {record.content}")
        if not new_topics:
            return None
        ranked: list[tuple[int, UserPreference]] = []
        for preference in (
            self._db.query(UserPreference)
            .filter(
                UserPreference.user_id == user_id,
                UserPreference.is_active.is_(True),
            )
            .all()
        ):
            if exclude is not None and preference.id == exclude.id:
                continue
            old_topics = self._topic_words(f"{preference.key} {preference.value}")
            overlap = len(new_topics & old_topics)
            if overlap == 0:
                continue
            if self._normalize_content(preference.value) == self._normalize_content(record.content):
                continue
            ranked.append((overlap, preference))
        if not ranked:
            return None
        ranked.sort(key=lambda item: -item[0])
        if len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
            return None
        return ranked[0][1]

    @staticmethod
    def _is_revision(messages: list[ConversationMessage]) -> bool:
        """True when the user explicitly revised something they said before."""
        for message in messages:
            lowered = message.content.casefold()
            if any(marker in lowered for marker in REVISION_MARKERS):
                return True
        return False

    @staticmethod
    def _topic_words(text: str) -> set[str]:
        """Topic words of a preference, ignoring generic wording.

        Singular forms are included so "favourite flowers" and "flower
        preference" share the topic "flower".
        """
        words: set[str] = set()
        for token in re.findall(r"[a-z0-9]+", text.casefold()):
            if len(token) < 4 or token in PREFERENCE_TOPIC_STOPWORDS:
                continue
            words.add(token)
            if len(token) > 4 and token.endswith("s"):
                words.add(token[:-1])
        return words

    async def _find_event_vector_duplicate(
        self,
        user_id: int,
        record: ExtractionRecord,
    ) -> EpisodicMemory | None:
        try:
            hits = await self._search_vectors(
                EVENT_COLLECTION,
                f"{record.title}\n{record.content}",
                user_id,
            )
        except Exception as exc:
            logger.warning("Event vector deduplication degraded: %s", exc)
            return None

        for hit in hits:
            score = self._hit_score(hit)
            if score <= VECTOR_DUPLICATE_THRESHOLD:
                continue
            payload = hit.get("payload") or {}
            if payload.get("user_id") != user_id:
                continue
            if payload.get("entity_type") != "event":
                continue
            event_id = payload.get("event_id")
            if not isinstance(event_id, int):
                continue
            event = (
                self._db.query(EpisodicMemory)
                .filter(
                    EpisodicMemory.id == event_id,
                    EpisodicMemory.user_id == user_id,
                )
                .first()
            )
            if event is not None:
                return event
        return None

    async def _delete_preference_vector(self, preference: UserPreference) -> None:
        """Remove a superseded preference from the vector collection."""
        try:
            vector_db = await self._get_vector_db()
            await asyncio.to_thread(
                vector_db.delete,
                PREFERENCE_COLLECTION,
                [str(preference_point_id(preference.id))],
            )
        except Exception as exc:
            logger.warning("Failed to remove vector for preference %d: %s", preference.id, exc)

    async def _index_preference(self, preference: UserPreference) -> bool:
        """Embed and upsert one preference in its dedicated vector collection."""
        try:
            point_id = preference_point_id(preference.id)
            payload = {
                "user_id": preference.user_id,
                "entity_type": "preference",
                "preference_id": preference.id,
                "kind": preference.kind,
                "confidence": preference.confidence,
                "created_at": preference.created_at.isoformat() if preference.created_at else None,
            }
            vector = await self._embed_text(preference.value)
            vector_db = await self._get_vector_db()
            succeeded = await asyncio.to_thread(
                vector_db.upsert,
                PREFERENCE_COLLECTION,
                [{"id": point_id, "vector": vector, "payload": payload}],
            )
        except Exception as exc:
            logger.warning("Preference %d embedding failed: %s", preference.id, exc)
            return False

        if succeeded is not True:
            logger.warning("Qdrant did not confirm preference %d embedding", preference.id)
            return False
        return True

    async def _index_event(self, event: EpisodicMemory) -> bool:
        """Embed and upsert one event in its dedicated vector collection."""
        try:
            point_id = event_point_id(event.id)
            context = event.context or {}
            title = str(context.get("title") or "")
            payload = {
                "user_id": event.user_id,
                "entity_type": "event",
                "event_id": event.id,
                "confidence": event.confidence,
                "created_at": event.created_at.isoformat() if event.created_at else None,
            }
            vector = await self._embed_text(f"{title}\n{event.content}")
            vector_db = await self._get_vector_db()
            succeeded = await asyncio.to_thread(
                vector_db.upsert,
                EVENT_COLLECTION,
                [{"id": point_id, "vector": vector, "payload": payload}],
            )
        except Exception as exc:
            logger.warning("Event %d embedding failed: %s", event.id, exc)
            return False

        if succeeded is not True:
            logger.warning("Qdrant did not confirm event %d embedding", event.id)
            return False
        return True

    async def _embed_text(self, text: str) -> list[float]:
        """Run synchronous embedding work outside the event-loop thread."""
        embedding_service = self._embedding_service or get_embedding_service()
        return await asyncio.to_thread(embedding_service.embed_strict, text)

    async def _get_vector_db(self) -> VectorDB:
        """Resolve the vector client without blocking the event loop on connection setup."""
        if self._vector_db is not None:
            return self._vector_db
        return await asyncio.to_thread(get_vector_db)

    async def _search_vectors(
        self,
        collection: str,
        text: str,
        user_id: int,
    ) -> list[dict]:
        """Search one user-scoped vector collection outside the event-loop thread."""
        vector = await self._embed_text(text)
        vector_db = await self._get_vector_db()
        return await asyncio.to_thread(
            vector_db.search,
            collection,
            vector,
            limit=5,
            filter_payload={"user_id": user_id},
        )

    @staticmethod
    def _hit_score(hit: dict) -> float:
        try:
            return float(hit.get("score", 0.0))
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _normalize_content(content: str) -> str:
        normalized = unicodedata.normalize("NFKC", content).casefold()
        normalized = normalized.replace("_", " ")
        normalized = re.sub(r"[^\w\s]+", " ", normalized)
        return " ".join(normalized.split())

    @staticmethod
    def _normalize_expertise_signal(value: str) -> tuple[str, str]:
        cleaned = re.sub(
            r"\s+(?:every\s+day|each\s+day|daily|regularly|often|all\s+the\s+time)\s*$",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip()
        if not cleaned:
            cleaned = value.strip()
        key = re.sub(r"[^a-z0-9]+", "_", cleaned.casefold()).strip("_")
        return key, cleaned

    @staticmethod
    def _truncate_preference_key(key: str, kind: str) -> str:
        normalized = re.sub(r"[^a-z0-9]+", "_", key.casefold()).strip("_")
        if not normalized:
            normalized = f"{kind}_memory"
        truncated = normalized[:MAX_PREFERENCE_KEY_LENGTH].rstrip("_")
        return truncated or f"{kind}_memory"[:MAX_PREFERENCE_KEY_LENGTH]

    @staticmethod
    def _preference_key(title: str, content: str, kind: str) -> str:
        key = re.sub(r"[^a-z0-9]+", "_", title.casefold()).strip("_")
        if not key:
            key = re.sub(r"[^a-z0-9]+", "_", content.casefold()).strip("_")
        return MemoryExtractionService._truncate_preference_key(key or f"{kind}_memory", kind)

    def _rollback_record_failure(self, exc: Exception | None = None) -> None:
        if not isinstance(exc, SQLAlchemyError) and self._db.is_active:
            return
        try:
            self._db.rollback()
        except Exception:
            logger.debug("Memory extraction record rollback failed", exc_info=True)


async def extract_memory_background(
    conversation_id: int,
    user_id: int,
    *,
    model: str | None = None,
    session_factory: SessionFactory | None = None,
) -> list[dict]:
    """Run extraction in a fresh session and isolate background failures."""
    factory = session_factory or _default_session_factory
    db: Session | None = None
    try:
        db = factory()
        return await MemoryExtractionService(db).extract(conversation_id, user_id, model=model)
    except Exception as exc:
        logger.error(
            "Background memory extraction failed for conversation %d: %s",
            conversation_id,
            exc,
            exc_info=True,
        )
        return []
    finally:
        if db is not None:
            try:
                db.close()
            except Exception as exc:
                logger.warning("Background memory extraction session close failed: %s", exc)


def _user_background_model(user_id: int) -> str | None:
    """The background model this user picked in Settings (empty when unset)."""
    try:
        from backend.app.db.session import SessionLocal
        from backend.app.models.privacy.user_settings import UserModelSettings

        db = SessionLocal()
        try:
            row = (
                db.query(UserModelSettings)
                .filter(UserModelSettings.user_id == user_id)
                .first()
            )
            return (row.background_model if row else None) or None
        finally:
            db.close()
    except Exception:
        return None


def background_jobs_enabled() -> bool:
    """Return whether in-process reply jobs may run in this process."""
    return "pytest" not in sys.modules


def _extraction_task_done(task: asyncio.Task[Any]) -> None:
    _EXTRACTION_TASKS.discard(task)
    for conversation_id, pending in list(_EXTRACTION_BY_CONVERSATION.items()):
        if pending is task:
            _EXTRACTION_BY_CONVERSATION.pop(conversation_id, None)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.error(
            "Background memory extraction task failed: %s",
            error,
            exc_info=(type(error), error, error.__traceback__),
        )


def schedule_memory_extraction(
    conversation_id: int,
    user_id: int,
    *,
    model: str | None = None,
    session_factory: SessionFactory | None = None,
) -> asyncio.Task[Any] | None:
    """Schedule extraction without blocking reply completion.

    Extraction makes its own LLM call. On a single local GPU that call
    competes with the user's next reply, and one extraction per message
    used to pile up until the GPU queue was minutes deep. Two guards:

    * only one extraction runs at a time (the LLM is the bottleneck), and
    * a newer extraction for the same conversation replaces the pending one —
      it learns from the latest turn anyway.
    """
    if not background_jobs_enabled():
        return None
    factory = session_factory or _default_session_factory

    previous = _EXTRACTION_BY_CONVERSATION.get(conversation_id)
    if previous is not None and not previous.done():
        previous.cancel()

    ctx = copy_request_id_context()
    async def _run() -> list[dict]:
        restore_request_id_context(ctx)
        async with _EXTRACTION_SLOT:
            return await extract_memory_background(
                conversation_id,
                user_id,
                model=model,
                session_factory=factory,
            )

    task = asyncio.create_task(_run())
    _EXTRACTION_TASKS.add(task)
    _EXTRACTION_BY_CONVERSATION[conversation_id] = task
    task.add_done_callback(_extraction_task_done)
    return task


async def cancel_memory_extraction_tasks() -> None:
    """Cancel and await outstanding per-reply extraction tasks."""
    tasks = list(_EXTRACTION_TASKS)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _EXTRACTION_TASKS.clear()
