"""Compatibility behavior for the personality prompt shim."""

from __future__ import annotations

import pytest

from backend.app.models.interaction.user import User
from backend.app.models.memory.long_term_memory import LongTermMemory
from backend.app.services.personality import build_system_prompt_async
from backend.app.services.personality.builder import build_system_prompt


def test_personality_builder_delegates_to_memory_context_protocol(db_session) -> None:
    user = User(username="personality-user", full_name="Protocol User", hashed_password="hash")
    db_session.add(user)
    db_session.flush()
    memory = LongTermMemory(
        user_id=user.id,
        category="fact",
        title="Database",
        content="The project uses PostgreSQL.",
        confidence=0.8,
    )
    db_session.add(memory)
    db_session.commit()

    prompt = build_system_prompt(
        db_session,
        user_id=user.id,
        user_message="Which database should we use?",
    )

    assert "USER PROFILE" in prompt
    assert "RELEVANT MEMORIES" in prompt
    assert "PostgreSQL" in prompt
    assert "=== USER DATA (DO NOT FABRICATE) ===" not in prompt
    assert memory.access_count == 1
    assert memory.confidence == pytest.approx(0.805)


@pytest.mark.asyncio
async def test_personality_package_exports_async_protocol_shim(db_session) -> None:
    user = User(username="personality-async", full_name="Async User", hashed_password="hash")
    db_session.add(user)
    db_session.commit()

    prompt = await build_system_prompt_async(
        db_session,
        user_id=user.id,
        user_message="Hello",
    )

    assert "USER PROFILE" in prompt
