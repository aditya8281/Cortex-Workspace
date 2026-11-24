"""Behavior tests for deterministic preference learning and storage."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Event
from time import perf_counter, sleep

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from backend.app.agents.token_counter import count_tokens
from backend.app.db.base import Base
from backend.app.models.interaction.user import User
from backend.app.models.memory.user_preference import UserPreference
from backend.app.schemas.memory.preference import PreferenceUpsert
from backend.app.services.memory.preferences import PreferenceLearner, PreferenceService
from backend.app.services.memory.protocol import ContextRequest
from backend.app.services.memory.providers import PreferencesProvider


@pytest.fixture()
def preference_task_db(tmp_path):
    database_name = f"preference_task_{tmp_path.name}"
    engine = create_engine(
        f"sqlite:///file:{database_name}?mode=memory&cache=shared&uri=true",
        connect_args={"check_same_thread": False, "uri": True},
        poolclass=NullPool,
    )
    keeper = engine.connect()
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    session = factory()
    try:
        yield session, factory
    finally:
        session.close()
        keeper.close()
        engine.dispose()


def _observe_while_transaction_pending(
    factory,
    user_id: int,
    data: PreferenceUpsert,
    commit_blocker,
) -> None:
    started = Event()

    def _observe() -> None:
        started.set()
        session = factory()
        try:
            PreferenceService(session).upsert(user_id, data)
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(_observe)
        assert started.wait(timeout=1.0)
        sleep(0.05)
        commit_blocker()
        future.result(timeout=5.0)


def _configure_mock_chat_task(monkeypatch, factory, captured: list[list]) -> None:
    from backend.app.api.v1.interaction import conversations
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.interaction.conversation import ConversationService
    from backend.app.services.memory import providers as provider_module

    monkeypatch.setattr("backend.app.db.session.SessionLocal", factory)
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
    monkeypatch.setattr(
        provider_module,
        "build_default_providers",
        lambda _purpose: (PreferencesProvider(),),
    )
    monkeypatch.setattr(provider_module, "record_retained_memory_usage", lambda *_args: 0)

    async def _resolve_model_id(_model=None):
        return "test-model"

    async def _resolve_context_window(_model=None, db=None):
        return 32768

    async def _chat_stream(messages, **_kwargs):
        captured.append(list(messages))
        yield {"type": "content", "text": "Answer"}

    monkeypatch.setattr(llm_manager, "resolve_model_id", _resolve_model_id)
    monkeypatch.setattr(llm_manager, "resolve_context_window", _resolve_context_window)
    monkeypatch.setattr(llm_manager, "chat_stream", _chat_stream)
    monkeypatch.setattr(conversations, "schedule_memory_extraction", lambda *_args, **_kwargs: None)


def test_learner_detects_brief_explanation_depth(db_session) -> None:
    user = User(username="preference-depth", full_name="Depth User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()

    learned = PreferenceLearner(db_session).learn(
        user.id,
        "Please explain briefly",
        source_id=42,
    )

    assert len(learned) == 1
    preference = learned[0]
    assert (preference.kind, preference.key, preference.value) == (
        "style",
        "explanation_depth",
        "concise",
    )
    assert preference.confidence == 0.5
    assert preference.source == "conversation"
    assert preference.source_id == 42
    assert preference.last_seen_at is not None


def test_learner_scans_canonical_depth_format_stack_project_constraint_and_tone_signals() -> None:
    learner = PreferenceLearner()
    cases = (
        ("Explain briefly", ("style", "explanation_depth", "concise")),
        ("I want an in-depth explanation", ("style", "explanation_depth", "in_depth")),
        ("Give me a detailed explanation", ("style", "explanation_depth", "in_depth")),
        ("Show this as a table", ("style", "response_format", "table")),
        ("Answer as bullet points", ("style", "response_format", "bullets")),
        ("Please show code", ("style", "response_format", "code")),
        ("I use Rust", ("expertise", "rust", "Rust")),
        ("We use Postgres", ("expertise", "postgres", "Postgres")),
        ("I'm building the Cortex memory engine", ("project", "cortex_memory_engine", "Cortex memory engine")),
        ("We're working on Apollo", ("project", "apollo", "Apollo")),
        ("Never use emojis", ("constraint", "no_emoji", "no_emoji")),
        ("Be concise", ("style", "tone", "concise")),
        ("Please be friendly", ("style", "tone", "friendly")),
        ("Friendly, please", ("style", "tone", "friendly")),
    )

    for message, expected in cases:
        assert expected in learner.scan(message)


def test_learner_normalizes_signal_case_to_canonical_values() -> None:
    learner = PreferenceLearner()

    project_signal = learner.scan("I'm building CORTEX MEMORY ENGINE")[0]
    stack_signal = learner.scan("We use POSTGRES")[0]

    assert (project_signal.kind, project_signal.key, project_signal.value) == (
        "project",
        "cortex_memory_engine",
        "Cortex memory engine",
    )
    assert (stack_signal.kind, stack_signal.key, stack_signal.value) == (
        "expertise",
        "postgres",
        "Postgres",
    )


def test_conflicting_value_replaces_only_when_candidate_exceeds_stored_by_twenty_percent(db_session) -> None:
    user = User(username="preference-conflict", full_name="Conflict User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    stored = UserPreference(
        user_id=user.id,
        kind="style",
        key="explanation_depth",
        value="concise",
        confidence=0.8,
        source="conversation",
        source_id=10,
        is_active=True,
    )
    db_session.add(stored)
    db_session.commit()

    learned = PreferenceLearner(db_session).learn(user.id, "Please explain in depth", source_id=20)

    assert len(learned) == 1
    db_session.refresh(stored)
    assert stored.value == "concise"
    assert stored.confidence == 0.8
    assert stored.source_id == 10


def test_relearning_same_value_adds_exactly_point_fifteen_and_caps_at_point_ninety_five(
    db_session,
) -> None:
    user = User(username="preference-reinforce", full_name="Reinforce User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    old_seen = datetime(2020, 1, 1)
    first = UserPreference(
        user_id=user.id,
        kind="style",
        key="explanation_depth",
        value="concise",
        confidence=0.5,
        source="conversation",
        source_id=10,
        last_seen_at=old_seen,
        is_active=True,
    )
    capped = UserPreference(
        user_id=user.id,
        kind="style",
        key="response_format",
        value="bullets",
        confidence=0.9,
        source="conversation",
        source_id=10,
        last_seen_at=old_seen,
        is_active=True,
    )
    db_session.add_all([first, capped])
    db_session.commit()

    learned = PreferenceLearner(db_session).learn(
        user.id,
        "Explain briefly and answer as bullet points",
        source_id=30,
    )

    assert len(learned) == 2
    db_session.refresh(first)
    db_session.refresh(capped)
    assert first.confidence == 0.65
    assert first.source_id == 30
    assert first.last_seen_at is not None
    assert first.last_seen_at > old_seen
    assert capped.confidence == 0.95


def test_conflict_at_exactly_twenty_percent_does_not_replace(db_session) -> None:
    user = User(username="preference-conflict-boundary", full_name="Boundary User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    stored = UserPreference(
        user_id=user.id,
        kind="style",
        key="explanation_depth",
        value="concise",
        confidence=0.75,
        source="conversation",
        is_active=True,
    )
    db_session.add(stored)
    db_session.commit()

    PreferenceLearner(db_session).learn(user.id, "Please explain in depth")

    db_session.refresh(stored)
    assert stored.value == "concise"
    assert stored.confidence == 0.75


def test_conflicting_value_replaces_when_candidate_exceeds_threshold(db_session) -> None:
    user = User(username="preference-conflict-win", full_name="Conflict User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    stored = UserPreference(
        user_id=user.id,
        kind="style",
        key="explanation_depth",
        value="concise",
        confidence=0.7,
        source="conversation",
        source_id=10,
        is_active=True,
    )
    db_session.add(stored)
    db_session.commit()

    learned = PreferenceLearner(db_session).learn(user.id, "Please explain in depth", source_id=20)

    assert len(learned) == 1
    db_session.refresh(stored)
    assert stored.value == "in_depth"
    assert stored.confidence == 0.85
    assert stored.source_id == 20


def test_preference_service_supports_user_scoped_crud_and_deactivation(db_session) -> None:
    user = User(username="preference-crud", full_name="CRUD User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    service = PreferenceService(db_session)

    created = service.create(
        user.id,
        PreferenceUpsert(
            kind="style",
            key="explanation_depth",
            value="concise",
            source="explicit",
            source_id=7,
        ),
    )

    assert service.get(user.id, created.id) == created
    assert service.list(user.id) == [created]

    updated = service.update(
        user.id,
        created.id,
        PreferenceUpsert(
            kind="style",
            key="response_format",
            value="bullets",
            confidence=0.9,
            source="explicit",
            source_id=8,
        ),
    )
    assert updated is not None
    assert (updated.kind, updated.key, updated.value) == ("style", "response_format", "bullets")
    assert updated.confidence == 0.9
    assert updated.source_id == 8

    assert service.deactivate(user.id, created.id) is True
    db_session.refresh(created)
    assert created.is_active is False
    assert service.list(user.id) == []


def test_preference_service_and_learner_isolate_users(db_session) -> None:
    first = User(username="preference-owner", full_name="Owner", hashed_password="hash")
    second = User(username="preference-other", full_name="Other", hashed_password="hash")
    db_session.add_all([first, second])
    db_session.flush()
    service = PreferenceService(db_session)

    owned = service.create(
        first.id,
        PreferenceUpsert(kind="style", key="explanation_depth", value="concise"),
    )
    other = service.create(
        second.id,
        PreferenceUpsert(kind="style", key="explanation_depth", value="in_depth"),
    )

    assert service.get(second.id, owned.id) is None
    assert (
        service.update(
            second.id,
            owned.id,
            PreferenceUpsert(kind="style", key="explanation_depth", value="formal"),
        )
        is None
    )
    assert service.deactivate(second.id, owned.id) is False
    assert [item.id for item in service.list(first.id)] == [owned.id]
    assert [item.id for item in service.list(second.id)] == [other.id]

    PreferenceLearner(db_session).learn(first.id, "Explain briefly")
    assert service.list(second.id) == [other]


def test_concurrent_new_preference_observations_reinforce_without_integrity_error(
    preference_task_db,
) -> None:
    session, factory = preference_task_db
    user = User(username="preference-concurrent-new", full_name="Concurrent User", hashed_password="hash")
    session.add(user)
    session.commit()

    blocker = factory()
    blocker.add(
        UserPreference(
            user_id=user.id,
            kind="style",
            key="explanation_depth",
            value="concise",
            confidence=0.5,
            source="conversation",
            source_id=1,
            is_active=True,
        )
    )
    blocker.flush()
    try:
        _observe_while_transaction_pending(
            factory,
            user.id,
            PreferenceUpsert(
                kind="style",
                key="explanation_depth",
                value="concise",
                source="conversation",
                source_id=2,
            ),
            blocker.commit,
        )
    finally:
        blocker.close()

    final_session = factory()
    try:
        preferences = (
            final_session.query(UserPreference)
            .filter(
                UserPreference.user_id == user.id,
                UserPreference.kind == "style",
                UserPreference.key == "explanation_depth",
            )
            .all()
        )
    finally:
        final_session.close()

    assert len(preferences) == 1
    assert preferences[0].confidence == pytest.approx(0.65)
    assert preferences[0].source == "conversation"
    assert preferences[0].source_id == 2


def test_concurrent_existing_preference_observations_use_sequential_confidence_semantics(
    preference_task_db,
) -> None:
    session, factory = preference_task_db
    user = User(username="preference-concurrent-existing", full_name="Concurrent User", hashed_password="hash")
    session.add(user)
    session.flush()
    session.add(
        UserPreference(
            user_id=user.id,
            kind="style",
            key="explanation_depth",
            value="concise",
            confidence=0.5,
            source="conversation",
            source_id=1,
            is_active=True,
        )
    )
    session.commit()

    blocker = factory()
    blocked = (
        blocker.query(UserPreference)
        .filter(
            UserPreference.user_id == user.id,
            UserPreference.kind == "style",
            UserPreference.key == "explanation_depth",
        )
        .one()
    )
    blocked.confidence = 0.65
    blocked.source_id = 2
    blocker.flush()
    try:
        _observe_while_transaction_pending(
            factory,
            user.id,
            PreferenceUpsert(
                kind="style",
                key="explanation_depth",
                value="concise",
                source="conversation",
                source_id=3,
            ),
            blocker.commit,
        )
    finally:
        blocker.close()

    final_session = factory()
    try:
        preference = (
            final_session.query(UserPreference)
            .filter(
                UserPreference.user_id == user.id,
                UserPreference.kind == "style",
                UserPreference.key == "explanation_depth",
            )
            .one()
        )
    finally:
        final_session.close()

    assert preference.confidence == pytest.approx(0.8)
    assert preference.source == "conversation"
    assert preference.source_id == 3


def test_normal_message_scan_stays_under_five_milliseconds() -> None:
    learner = PreferenceLearner()
    message = "Can you help me understand how this function handles errors?"

    started = perf_counter()
    for _ in range(100):
        learner.scan(message)
    average_ms = (perf_counter() - started) * 1000 / 100

    assert average_ms < 5.0


def test_preference_upsert_schema_normalizes_keys_and_rejects_invalid_kind_and_source() -> None:
    payload = PreferenceUpsert(
        kind="style",
        key=" Explanation Depth ",
        value=" concise ",
    )

    assert payload.key == "explanation_depth"
    assert payload.value == "concise"
    assert payload.confidence == 0.5
    assert payload.source == "conversation"
    assert (
        PreferenceUpsert(
            kind="style",
            key="explanation_depth",
            value="concise",
            source="profile",
        ).source
        == "profile"
    )

    with pytest.raises(ValidationError):
        PreferenceUpsert(kind="invalid", key="anything", value="value")

    with pytest.raises(ValidationError):
        PreferenceUpsert(
            kind="style",
            key="explanation_depth",
            value="concise",
            source="unknown",
        )


def test_case_variation_reinforces_same_canonical_project_value(db_session) -> None:
    user = User(username="preference-case", full_name="Case User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    stored = UserPreference(
        user_id=user.id,
        kind="project",
        key="cortex_memory_engine",
        value="Cortex memory engine",
        confidence=0.5,
        source="conversation",
        is_active=True,
    )
    db_session.add(stored)
    db_session.commit()

    PreferenceLearner(db_session).learn(user.id, "I'm building CORTEX MEMORY ENGINE")

    db_session.refresh(stored)
    assert stored.value == "Cortex memory engine"
    assert stored.confidence == 0.65


def test_case_only_reinforcement_preserves_stored_display_spelling(db_session) -> None:
    user = User(username="preference-case-display", full_name="Case User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    stored = UserPreference(
        user_id=user.id,
        kind="project",
        key="cortex_memory_engine",
        value="Cortex Memory Engine",
        confidence=0.5,
        source="conversation",
        is_active=True,
    )
    db_session.add(stored)
    db_session.commit()

    PreferenceService(db_session).upsert(
        user.id,
        PreferenceUpsert(
            kind="project",
            key="cortex_memory_engine",
            value="cortex memory engine",
            source="conversation",
            source_id=20,
        ),
    )

    db_session.refresh(stored)
    assert stored.value == "Cortex Memory Engine"
    assert stored.confidence == pytest.approx(0.65)
    assert stored.source_id == 20


@pytest.mark.asyncio
async def test_preferences_provider_caps_rendered_rows_at_six_hundred_tokens(preference_task_db) -> None:
    session, factory = preference_task_db
    user = User(username="preference-cap", full_name="Cap User", hashed_password="hash")
    session.add(user)
    session.flush()
    session.add_all(
        [
            UserPreference(
                user_id=user.id,
                kind="topic",
                key=f"topic_{index}",
                value=f"Preference topic {index} with enough readable words to consume context budget",
                confidence=0.5,
            )
            for index in range(180)
        ]
    )
    session.commit()

    block = await PreferencesProvider().provide(
        ContextRequest(
            session_factory=factory,
            user_id=user.id,
            user_message="Which preference topics should I work on?",
        )
    )

    assert block is not None
    assert block.items
    assert count_tokens(block.text) <= 600
    assert "Preference topic 0" in block.text


@pytest.mark.asyncio
async def test_preferences_provider_bounds_query_and_rendering_work(
    monkeypatch,
    preference_task_db,
) -> None:
    from backend.app.services.memory import providers as provider_module
    from backend.app.services.memory.providers import PREFERENCE_PROVIDER_MAX_ROWS

    session, factory = preference_task_db
    user = User(username="preference-bounded", full_name="Bounded User", hashed_password="hash")
    session.add(user)
    session.flush()
    session.add_all(
        [
            UserPreference(
                user_id=user.id,
                kind="topic",
                key=f"bounded_topic_{index}",
                value=f"topic {index}",
                confidence=0.5,
            )
            for index in range(PREFERENCE_PROVIDER_MAX_ROWS + 50)
        ]
    )
    session.commit()

    statements: list[tuple[str, object]] = []
    engine = session.get_bind()
    token_calls = 0
    original_count_tokens = provider_module.count_tokens

    def _tracked_count_tokens(text: str) -> int:
        nonlocal token_calls
        token_calls += 1
        return original_count_tokens(text)

    monkeypatch.setattr(provider_module, "count_tokens", _tracked_count_tokens)

    def _capture_select(_conn, _cursor, statement, parameters, _context, _executemany):
        if "FROM user_preferences" in statement:
            statements.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", _capture_select)
    try:
        block = await PreferencesProvider().provide(
            ContextRequest(
                session_factory=factory,
                user_id=user.id,
                user_message="Which topic should I work on?",
            )
        )
    finally:
        event.remove(engine, "before_cursor_execute", _capture_select)

    assert block is not None
    assert statements
    statement, parameters = statements[0]
    assert "LIMIT" in statement.upper()
    assert PREFERENCE_PROVIDER_MAX_ROWS in parameters
    assert len(block.items) <= PREFERENCE_PROVIDER_MAX_ROWS
    assert token_calls <= PREFERENCE_PROVIDER_MAX_ROWS + 5
    assert count_tokens(block.text) <= 600


@pytest.mark.asyncio
async def test_preferences_provider_ranks_confidence_then_recency_and_groups_by_kind(
    preference_task_db,
) -> None:
    session, factory = preference_task_db
    user = User(username="preference-provider-rank", full_name="Rank User", hashed_password="hash")
    other = User(username="preference-provider-other", full_name="Other", hashed_password="hash")
    session.add_all([user, other])
    session.flush()
    session.add_all(
        [
            UserPreference(
                user_id=user.id,
                kind="expertise",
                key="python",
                value="Python",
                confidence=0.9,
                last_seen_at=datetime(2026, 1, 1),
            ),
            UserPreference(
                user_id=user.id,
                kind="style",
                key="explanation_depth",
                value="concise",
                confidence=0.8,
                last_seen_at=datetime(2026, 1, 2),
            ),
            UserPreference(
                user_id=user.id,
                kind="style",
                key="response_format",
                value="bullets",
                confidence=0.8,
                last_seen_at=datetime(2026, 1, 1),
            ),
            UserPreference(
                user_id=other.id,
                kind="style",
                key="explanation_depth",
                value="private_other_user_value",
                confidence=1.0,
            ),
        ]
    )
    session.commit()

    block = await PreferencesProvider().provide(
        ContextRequest(
            session_factory=factory,
            user_id=user.id,
            user_message="How should I write Python code?",
        )
    )

    assert block is not None
    assert [item["key"] for item in block.items] == [
        "python",
        "explanation_depth",
        "response_format",
    ]
    assert "Known expertise" in block.text
    assert "Response style" in block.text
    assert block.text.index("Explanation depth: concise") < block.text.index("Response format: bullets")
    assert "private_other_user_value" not in block.text


@pytest.mark.asyncio
async def test_inline_learning_runs_after_persistence_for_current_user_and_reaches_next_context(
    monkeypatch,
    preference_task_db,
) -> None:
    from backend.app.api.v1.interaction import conversations
    from backend.app.models.interaction.conversation import Conversation, ConversationMessage
    from backend.app.services.interaction.conversation import ConversationService

    session, factory = preference_task_db
    owner = User(username="preference-owner-inline", full_name="Owner", hashed_password="hash")
    other = User(username="preference-other-inline", full_name="Other", hashed_password="hash")
    session.add_all([owner, other])
    session.flush()
    conversation = Conversation(user_id=owner.id, title="Inline learning")
    session.add(conversation)
    session.add(
        UserPreference(
            user_id=other.id,
            kind="style",
            key="explanation_depth",
            value="private_other_user_value",
            confidence=1.0,
        )
    )
    session.commit()

    events: list[tuple[str, object]] = []
    original_add_message = ConversationService.add_message
    original_learn = PreferenceLearner.learn

    def _tracked_add_message(self, conversation_id, role, content, **kwargs):
        message = original_add_message(self, conversation_id, role, content, **kwargs)
        if role == "user":
            events.append(("persisted", content))
        return message

    def _tracked_learn(self, user_id, message, **kwargs):
        events.append(("learned", user_id))
        probe = factory()
        try:
            persisted_count = (
                probe.query(ConversationMessage)
                .filter(
                    ConversationMessage.conversation_id == conversation.id,
                    ConversationMessage.role == "user",
                    ConversationMessage.content == message,
                )
                .count()
            )
        finally:
            probe.close()
        assert persisted_count == 1
        return original_learn(self, user_id, message, **kwargs)

    monkeypatch.setattr(ConversationService, "add_message", _tracked_add_message)
    monkeypatch.setattr(PreferenceLearner, "learn", _tracked_learn)
    captured: list[list] = []
    _configure_mock_chat_task(monkeypatch, factory, captured)

    await conversations._generate_response_task_impl(
        conversation.id,
        "Please explain briefly",
        user_id=owner.id,
        model="test-model",
    )

    assert events == [
        ("persisted", "Please explain briefly"),
        ("learned", owner.id),
    ]
    assert captured
    system_prompt = captured[0][0].content
    assert "Explanation depth: concise" in system_prompt
    assert "private_other_user_value" not in system_prompt
    owner_preferences = session.query(UserPreference).filter(UserPreference.user_id == owner.id).all()
    assert [(item.key, item.value) for item in owner_preferences] == [("explanation_depth", "concise")]


@pytest.mark.asyncio
async def test_chat_task_uses_authenticated_user_id_instead_of_client_ownership(
    monkeypatch,
    preference_task_db,
) -> None:
    from backend.app.api.v1.interaction import conversations
    from backend.app.models.interaction.conversation import Conversation
    from backend.app.schemas.interaction.conversation import SendMessageRequest
    from backend.app.services.interaction.conversation import ConversationService
    from backend.app.services.interaction.stream_manager import stream_manager

    session, _factory = preference_task_db
    owner = User(username="preference-auth-owner", full_name="Owner", hashed_password="hash")
    other = User(username="preference-auth-other", full_name="Other", hashed_password="hash")
    session.add_all([owner, other])
    session.flush()
    conversation = Conversation(user_id=owner.id, title="Authenticated ownership")
    session.add(conversation)
    session.commit()

    captured: dict[str, object] = {}

    async def _capture_task(conversation_id, content, user_id, model=None):
        captured.update(
            conversation_id=conversation_id,
            content=content,
            user_id=user_id,
            model=model,
        )
        buffer = stream_manager.get_buffer(conversation_id)
        if buffer is not None:
            buffer.mark_done()

    monkeypatch.setattr(
        conversations,
        "_get_svc",
        lambda db, _user_id: ConversationService(db),
    )
    monkeypatch.setattr(conversations, "_generate_response_task", _capture_task)
    payload = SendMessageRequest.model_validate(
        {
            "content": "Please explain briefly",
            "user_id": other.id,
        }
    )

    result = await conversations.send_message(
        conversation.id,
        payload,
        db=session,
        current_user=owner,
    )
    await asyncio.sleep(0)

    assert result["status"] == "generating"
    assert captured == {
        "conversation_id": conversation.id,
        "content": "Please explain briefly",
        "user_id": owner.id,
        "model": None,
    }


@pytest.mark.asyncio
async def test_inline_learning_failure_is_logged_and_reply_continues(
    monkeypatch,
    preference_task_db,
    caplog,
) -> None:
    from backend.app.api.v1.interaction import conversations
    from backend.app.models.interaction.conversation import Conversation, ConversationMessage

    session, factory = preference_task_db
    user = User(username="preference-failure", full_name="Failure User", hashed_password="hash")
    session.add(user)
    session.flush()
    conversation = Conversation(user_id=user.id, title="Failure isolation")
    session.add(conversation)
    session.commit()

    def _fail_learn(*_args, **_kwargs):
        raise RuntimeError("preference learner unavailable")

    monkeypatch.setattr(PreferenceLearner, "learn", _fail_learn)
    captured: list[list] = []
    _configure_mock_chat_task(monkeypatch, factory, captured)
    caplog.set_level("DEBUG", logger="backend.app.api.v1.interaction.conversations")

    await conversations._generate_response_task_impl(
        conversation.id,
        "Please explain briefly",
        user_id=user.id,
        model="test-model",
    )

    assert captured
    assistant_messages = (
        session.query(ConversationMessage)
        .filter(
            ConversationMessage.conversation_id == conversation.id,
            ConversationMessage.role == "assistant",
        )
        .all()
    )
    assert [message.content for message in assistant_messages] == ["Answer"]
    assert "Inline preference learning failed" in caplog.text


@pytest.mark.asyncio
async def test_inline_learning_survives_learner_and_rollback_failures(
    monkeypatch,
    preference_task_db,
    caplog,
) -> None:
    from sqlalchemy.orm import Session

    from backend.app.api.v1.interaction import conversations
    from backend.app.models.interaction.conversation import Conversation, ConversationMessage

    session, _factory = preference_task_db
    user = User(username="preference-rollback-failure", full_name="Rollback User", hashed_password="hash")
    session.add(user)
    session.flush()
    conversation = Conversation(user_id=user.id, title="Rollback failure isolation")
    session.add(conversation)
    session.commit()

    class _RollbackFailingSession(Session):
        def rollback(self) -> None:
            raise RuntimeError("preference rollback unavailable")

    failing_factory = sessionmaker(
        bind=session.get_bind(),
        class_=_RollbackFailingSession,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    def _fail_learn(*_args, **_kwargs):
        raise RuntimeError("preference learner unavailable")

    monkeypatch.setattr(PreferenceLearner, "learn", _fail_learn)
    captured: list[list] = []
    _configure_mock_chat_task(monkeypatch, failing_factory, captured)
    caplog.set_level("DEBUG", logger="backend.app.api.v1.interaction.conversations")

    await conversations._generate_response_task_impl(
        conversation.id,
        "Please explain briefly",
        user_id=user.id,
        model="test-model",
    )

    assert captured
    assistant_messages = (
        session.query(ConversationMessage)
        .filter(
            ConversationMessage.conversation_id == conversation.id,
            ConversationMessage.role == "assistant",
        )
        .all()
    )
    assert [message.content for message in assistant_messages] == ["Answer"]
    assert "preference learner unavailable" in caplog.text
    assert "preference rollback unavailable" in caplog.text
