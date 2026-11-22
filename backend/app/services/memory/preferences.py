"""User-scoped preference storage and deterministic inline learning."""

from __future__ import annotations

import re
import time
import unicodedata
from datetime import datetime, timezone
from typing import NamedTuple

from sqlalchemy import and_, case, func, or_, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.sql.dml import Update

from backend.app.models.memory.user_preference import UserPreference
from backend.app.schemas.memory.preference import PreferenceKind, PreferenceSource, PreferenceUpsert

CONFIDENCE_STEP = 0.15
MAX_LEARNED_CONFIDENCE = 0.95
CONFLICT_THRESHOLD_NUMERATOR = 6
CONFLICT_THRESHOLD_DENOMINATOR = 5
UPSERT_MAX_ATTEMPTS = 8
UPSERT_RETRY_BASE_DELAY_SECONDS = 0.01

_DEPTH_CONCISE = re.compile(
    r"\b(?:explain\s+(?:briefly|quickly|concisely)|keep\s+(?:it\s+)?(?:short|brief))\b",
    re.IGNORECASE,
)
_DEPTH_DETAILED = re.compile(
    r"\b(?:in[-\s]+depth|detailed\s+(?:explanation|answer|response)|go\s+deep)\b",
    re.IGNORECASE,
)
_FORMAT_TABLE = re.compile(r"\bas\s+(?:a\s+)?table\b", re.IGNORECASE)
_FORMAT_BULLETS = re.compile(
    r"\b(?:as|in|use)\s+(?:bullet\s+points?|bullets?)\b",
    re.IGNORECASE,
)
_FORMAT_CODE = re.compile(r"\bshow\s+(?:me\s+)?(?:the\s+)?code\b", re.IGNORECASE)
_STACK = re.compile(
    r"\b(?:i|we)\s+(?:use|used|am\s+using|are\s+using|work\s+with|working\s+with)\s+([^.;!?]+)",
    re.IGNORECASE,
)
_PROJECT = re.compile(
    r"\b(?:i\s*(?:'m|\s+am)|we\s*(?:'re|\s+are))\s+"
    r"(?:currently\s+)?(?:building|developing|working\s+on)\s+([^.;!?]+)",
    re.IGNORECASE,
)
_CONSTRAINT = re.compile(
    r"\b(?:never|do\s+not|don't)\s+use\s+([^.;!?]+)|\balways\s+(?:do|use)\s+([^.;!?]+)",
    re.IGNORECASE,
)
_NO_EMOJI = re.compile(r"\bno\s+emojis?\b", re.IGNORECASE)
_TONE_CONCISE = re.compile(r"\b(?:be\s+concise|no\s+fluff)\b", re.IGNORECASE)
_TONE_FRIENDLY = re.compile(r"\b(?:be\s+)?friendly\b", re.IGNORECASE)
_TONE_FORMAL = re.compile(r"\bbe\s+formal\b", re.IGNORECASE)

_STACK_NAMES = {
    "python": "Python",
    "rust": "Rust",
    "javascript": "JavaScript",
    "js": "JavaScript",
    "typescript": "TypeScript",
    "ts": "TypeScript",
    "postgres": "Postgres",
    "postgresql": "PostgreSQL",
    "fastapi": "FastAPI",
    "django": "Django",
    "react": "React",
    "docker": "Docker",
    "kubernetes": "Kubernetes",
    "k8s": "Kubernetes",
    "sqlalchemy": "SQLAlchemy",
    "golang": "Go",
}
_PROJECT_NAMES = {
    "cortex memory engine": "Cortex memory engine",
}
_PROJECT_STOP_WORDS = {
    "and",
    "as",
    "at",
    "because",
    "but",
    "for",
    "from",
    "in",
    "since",
    "to",
    "when",
    "while",
    "with",
}


class PreferenceSignal(NamedTuple):
    """One canonical preference detected in a user message."""

    kind: PreferenceKind
    key: str
    value: str


class PreferenceService:
    """Persist preferences with mandatory user ownership checks."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def list(
        self,
        user_id: int,
        *,
        active_only: bool = True,
        kind: str | None = None,
        limit: int = 100,
    ) -> list[UserPreference]:
        """List preferences owned by one user, strongest and most recent first."""
        query = self.db.query(UserPreference).filter(UserPreference.user_id == user_id)
        if active_only:
            query = query.filter(UserPreference.is_active.is_(True))
        if kind is not None:
            query = query.filter(UserPreference.kind == kind)
        return (
            query.order_by(
                UserPreference.confidence.desc(),
                UserPreference.last_seen_at.desc(),
                UserPreference.id.asc(),
            )
            .limit(limit)
            .all()
        )

    def get(self, user_id: int, preference_id: int) -> UserPreference | None:
        """Get one preference only when it belongs to the requested user."""
        return (
            self.db.query(UserPreference)
            .filter(
                UserPreference.id == preference_id,
                UserPreference.user_id == user_id,
            )
            .first()
        )

    def create(self, user_id: int, data: PreferenceUpsert) -> UserPreference:
        """Create one preference for a user."""
        now = datetime.now(timezone.utc)
        preference = UserPreference(
            user_id=user_id,
            kind=data.kind,
            key=data.key,
            value=data.value,
            confidence=data.confidence,
            source=data.source,
            source_id=data.source_id,
            last_seen_at=now,
            is_active=True,
        )
        self.db.add(preference)
        self.db.commit()
        self.db.refresh(preference)
        return preference

    def update(
        self,
        user_id: int,
        preference_id: int,
        data: PreferenceUpsert,
    ) -> UserPreference | None:
        """Replace one user-owned preference's mutable fields."""
        preference = self.get(user_id, preference_id)
        if preference is None:
            return None
        preference.kind = data.kind
        preference.key = data.key
        preference.value = data.value
        preference.confidence = data.confidence
        preference.source = data.source
        preference.source_id = data.source_id
        preference.last_seen_at = datetime.now(timezone.utc)
        preference.updated_at = datetime.now(timezone.utc)
        self.db.commit()
        self.db.refresh(preference)
        return preference

    def deactivate(self, user_id: int, preference_id: int) -> bool:
        """Deactivate one user-owned preference while retaining its audit row."""
        preference = self.get(user_id, preference_id)
        if preference is None:
            return False
        preference.is_active = False
        preference.updated_at = datetime.now(timezone.utc)
        self.db.commit()
        return True

    @staticmethod
    def _is_unique_constraint_error(exc: IntegrityError) -> bool:
        """Return whether an integrity error is a retryable unique-key race."""
        original = getattr(exc, "orig", exc)
        sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
        if sqlstate == "23505":
            return True
        message = str(original).lower()
        return "unique constraint" in message or "duplicate key value" in message

    @staticmethod
    def _is_retryable_lock_error(exc: OperationalError) -> bool:
        """Return whether a database error represents transient write contention."""
        message = str(getattr(exc, "orig", exc)).lower()
        return any(
            marker in message
            for marker in (
                "database is locked",
                "database table is locked",
                "deadlock detected",
                "lock timeout",
                "lock wait timeout",
                "could not serialize access",
                "serialization failure",
            )
        )

    @staticmethod
    def _upsert_statement(user_id: int, data: PreferenceUpsert, now: datetime) -> Update:
        """Build one atomic conditional update for an existing active row."""
        stored_confidence = UserPreference.confidence
        candidate_confidence = case(
            (stored_confidence + CONFIDENCE_STEP > MAX_LEARNED_CONFIDENCE, MAX_LEARNED_CONFIDENCE),
            else_=stored_confidence + CONFIDENCE_STEP,
        )
        same_value = func.lower(UserPreference.value) == func.lower(data.value)
        conflict_wins = and_(
            ~same_value,
            candidate_confidence * CONFLICT_THRESHOLD_DENOMINATOR > stored_confidence * CONFLICT_THRESHOLD_NUMERATOR,
        )
        accepted = or_(same_value, conflict_wins)
        return (
            update(UserPreference)
            .where(
                UserPreference.user_id == user_id,
                UserPreference.kind == data.kind,
                UserPreference.key == data.key,
                UserPreference.is_active.is_(True),
            )
            .values(
                value=case((conflict_wins, data.value), else_=UserPreference.value),
                confidence=case((accepted, candidate_confidence), else_=stored_confidence),
                source=case((accepted, data.source), else_=UserPreference.source),
                source_id=case((accepted, data.source_id), else_=UserPreference.source_id),
                last_seen_at=case((accepted, now), else_=UserPreference.last_seen_at),
                updated_at=case((accepted, now), else_=UserPreference.updated_at),
            )
            .execution_options(synchronize_session=False)
        )

    def upsert(self, user_id: int, data: PreferenceUpsert) -> UserPreference:
        """Create or reinforce one active preference atomically for one user."""
        for attempt in range(UPSERT_MAX_ATTEMPTS):
            now = datetime.now(timezone.utc)
            preference: UserPreference | None = None
            try:
                with self.db.begin_nested():
                    self.db.execute(self._upsert_statement(user_id, data, now))
                    self.db.expire_all()
                    preference = (
                        self.db.query(UserPreference)
                        .filter(
                            UserPreference.user_id == user_id,
                            UserPreference.kind == data.kind,
                            UserPreference.key == data.key,
                            UserPreference.is_active.is_(True),
                        )
                        .first()
                    )
                    if preference is None:
                        preference = UserPreference(
                            user_id=user_id,
                            kind=data.kind,
                            key=data.key,
                            value=data.value,
                            confidence=data.confidence,
                            source=data.source,
                            source_id=data.source_id,
                            last_seen_at=now,
                            is_active=True,
                        )
                        self.db.add(preference)
                        self.db.flush()
                assert preference is not None
                self.db.commit()
                self.db.refresh(preference)
                return preference
            except IntegrityError as exc:
                self.db.rollback()
                if not self._is_unique_constraint_error(exc) or attempt == UPSERT_MAX_ATTEMPTS - 1:
                    raise
            except OperationalError as exc:
                self.db.rollback()
                if not self._is_retryable_lock_error(exc) or attempt == UPSERT_MAX_ATTEMPTS - 1:
                    raise
            time.sleep(UPSERT_RETRY_BASE_DELAY_SECONDS * (2**attempt))
        raise RuntimeError("Preference upsert retry loop exhausted")


class PreferenceLearner:
    """Detect and persist preferences using deterministic local patterns."""

    def __init__(self, db: Session | None = None, *, service: PreferenceService | None = None) -> None:
        if service is None and db is not None:
            service = PreferenceService(db)
        self.service = service

    @staticmethod
    def _normalize(message: str) -> str:
        """Normalize Unicode and whitespace while preserving captured value case."""
        normalized = unicodedata.normalize("NFKC", message)
        normalized = normalized.replace("’", "'")
        return " ".join(normalized.split())

    @staticmethod
    def _slug(value: str) -> str:
        """Create a stable lowercase slug for a canonical preference key."""
        return re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")

    @staticmethod
    def _stack_name(value: str) -> str:
        """Return canonical display spelling for a known technology."""
        normalized = " ".join(value.casefold().split())
        return _STACK_NAMES.get(normalized, value.strip())

    @classmethod
    def _stack_signals(cls, message: str) -> list[PreferenceSignal]:
        signals: list[PreferenceSignal] = []
        for match in _STACK.finditer(message):
            candidates = re.split(r"\s*(?:,|\band\b|&|/)\s*", match.group(1), flags=re.IGNORECASE)
            for candidate in candidates:
                words = candidate.strip().split()
                kept: list[str] = []
                for word in words:
                    if word.casefold() in _PROJECT_STOP_WORDS:
                        break
                    kept.append(word)
                    if len(kept) == 3:
                        break
                if not kept:
                    continue
                value = cls._stack_name(" ".join(kept))
                key = cls._slug(value)
                if key:
                    signals.append(PreferenceSignal("expertise", key, value))
        return signals

    @classmethod
    def _project_signals(cls, message: str) -> list[PreferenceSignal]:
        signals: list[PreferenceSignal] = []
        for match in _PROJECT.finditer(message):
            value = re.sub(
                r"^(?:the|a|an|my|our)\s+",
                "",
                match.group(1).strip(),
                flags=re.IGNORECASE,
            ).strip(" ,")
            value = _PROJECT_NAMES.get(value.casefold(), value)
            key = cls._slug(value)
            if key:
                signals.append(PreferenceSignal("project", key, value))
        return signals

    @classmethod
    def _constraint_signals(cls, message: str) -> list[PreferenceSignal]:
        signals: list[PreferenceSignal] = []
        for match in _CONSTRAINT.finditer(message):
            phrase = match.group(1) or match.group(2) or ""
            words = phrase.strip().split()
            kept: list[str] = []
            for word in words:
                if word.casefold() in _PROJECT_STOP_WORDS:
                    break
                kept.append(word)
                if len(kept) == 3:
                    break
            phrase = " ".join(kept)
            key = cls._slug(phrase)
            if not key:
                continue
            key = f"no_{key}" if match.group(1) else f"always_{key}"
            if key == "no_emojis":
                key = "no_emoji"
            signals.append(PreferenceSignal("constraint", key, key))
        if _NO_EMOJI.search(message):
            signals.append(PreferenceSignal("constraint", "no_emoji", "no_emoji"))
        return signals

    def scan(self, message: str) -> list[PreferenceSignal]:
        """Return canonical preference signals without touching the database."""
        normalized = self._normalize(message)
        signals: list[PreferenceSignal] = []

        concise = _DEPTH_CONCISE.search(normalized)
        detailed = _DEPTH_DETAILED.search(normalized)
        if concise and detailed:
            if detailed.start() > concise.start():
                signals.append(PreferenceSignal("style", "explanation_depth", "in_depth"))
            else:
                signals.append(PreferenceSignal("style", "explanation_depth", "concise"))
        elif concise:
            signals.append(PreferenceSignal("style", "explanation_depth", "concise"))
        elif detailed:
            signals.append(PreferenceSignal("style", "explanation_depth", "in_depth"))

        if _FORMAT_TABLE.search(normalized):
            signals.append(PreferenceSignal("style", "response_format", "table"))
        if _FORMAT_BULLETS.search(normalized):
            signals.append(PreferenceSignal("style", "response_format", "bullets"))
        if _FORMAT_CODE.search(normalized):
            signals.append(PreferenceSignal("style", "response_format", "code"))

        signals.extend(self._stack_signals(normalized))
        signals.extend(self._project_signals(normalized))
        signals.extend(self._constraint_signals(normalized))

        if _TONE_FRIENDLY.search(normalized):
            signals.append(PreferenceSignal("style", "tone", "friendly"))
        elif _TONE_FORMAL.search(normalized):
            signals.append(PreferenceSignal("style", "tone", "formal"))
        elif _TONE_CONCISE.search(normalized):
            signals.append(PreferenceSignal("style", "tone", "concise"))

        deduplicated: list[PreferenceSignal] = []
        seen: set[tuple[str, str]] = set()
        for signal in reversed(signals):
            identity = (signal.kind, signal.key)
            if identity in seen:
                continue
            seen.add(identity)
            deduplicated.append(signal)
        deduplicated.reverse()
        return deduplicated

    def learn(
        self,
        user_id: int,
        message: str,
        *,
        source: PreferenceSource = "conversation",
        source_id: int | None = None,
    ) -> list[UserPreference]:
        """Learn all canonical signals in one user message."""
        if self.service is None:
            raise RuntimeError("PreferenceLearner requires a database session to persist preferences")
        learned: list[UserPreference] = []
        for signal in self.scan(message):
            learned.append(
                self.service.upsert(
                    user_id,
                    PreferenceUpsert(
                        kind=signal.kind,
                        key=signal.key,
                        value=signal.value,
                        source=source,
                        source_id=source_id,
                    ),
                )
            )
        return learned
