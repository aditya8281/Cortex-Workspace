"""Tests for newest-first conversation context selection."""

from __future__ import annotations

from backend.app.models.interaction.conversation import Conversation, ConversationMessage
from backend.app.services.interaction.conversation import ConversationService


def test_get_messages_returns_newest_window_in_chronological_order(db_session) -> None:
    conversation = Conversation(user_id=1, title="Newest window")
    db_session.add(conversation)
    db_session.flush()
    for index in range(20):
        db_session.add(
            ConversationMessage(
                conversation_id=conversation.id,
                role="user" if index % 2 == 0 else "assistant",
                content=f"message-{index}",
                tokens=1,
            )
        )
    db_session.commit()

    messages = ConversationService(db_session).get_messages(conversation.id, limit=5)

    assert [message.content for message in messages] == [
        "message-15",
        "message-16",
        "message-17",
        "message-18",
        "message-19",
    ]


def test_get_messages_rejects_non_positive_limits(db_session) -> None:
    conversation = Conversation(user_id=1, title="Empty window")
    db_session.add(conversation)
    db_session.flush()
    db_session.add(
        ConversationMessage(
            conversation_id=conversation.id,
            role="user",
            content="message",
            tokens=1,
        )
    )
    db_session.commit()

    service = ConversationService(db_session)

    assert service.get_messages(conversation.id, limit=0) == []
    assert service.get_messages(conversation.id, limit=-1) == []


def test_message_reads_are_scoped_to_authenticated_user(db_session) -> None:
    conversation = Conversation(user_id=1, title="Private conversation")
    db_session.add(conversation)
    db_session.flush()
    db_session.add(
        ConversationMessage(
            conversation_id=conversation.id,
            role="user",
            content="private message",
            tokens=1,
        )
    )
    db_session.commit()
    service = ConversationService(db_session)

    assert service.get_messages(conversation.id, limit=10, user_id=1)
    assert service.get_messages(conversation.id, limit=10, user_id=2) == []
    assert service.get_context_messages(conversation.id, max_tokens=100, user_id=1)
    assert service.get_context_messages(conversation.id, max_tokens=100, user_id=2) == []


def test_context_budget_trims_newest_message_by_actual_token_count(db_session) -> None:
    from backend.app.agents.token_counter import count_tokens

    conversation = Conversation(user_id=1, title="Exact trim")
    db_session.add(conversation)
    db_session.flush()
    db_session.add(
        ConversationMessage(
            conversation_id=conversation.id,
            role="user",
            content="é" * 100,
            tokens=100,
        )
    )
    db_session.commit()

    messages = ConversationService(db_session).get_context_messages(
        conversation.id,
        max_tokens=8,
    )

    assert len(messages) == 1
    assert messages[0].content
    assert count_tokens(messages[0].content) <= 8
    assert messages[0].tokens == count_tokens(messages[0].content)


def test_context_budget_keeps_newest_message_from_600_turns(db_session) -> None:
    conversation = Conversation(user_id=1, title="Large history")
    db_session.add(conversation)
    db_session.flush()
    for index in range(600):
        db_session.add(
            ConversationMessage(
                conversation_id=conversation.id,
                role="user" if index % 2 == 0 else "assistant",
                content=str(index),
                tokens=1,
            )
        )
    db_session.commit()

    messages = ConversationService(db_session).get_context_messages(
        conversation.id,
        max_tokens=100,
    )

    assert len(messages) == 100
    assert messages[-1].content == "599"
    assert "0" not in {message.content for message in messages}
