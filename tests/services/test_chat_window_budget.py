"""Tests for model-aware chat window budgeting."""

from __future__ import annotations

from backend.app.agents.token_counter import count_message_tokens
from backend.app.services.interaction import chat_window


def test_budget_reserves_output_and_each_tool_iteration(monkeypatch) -> None:
    monkeypatch.setattr(chat_window.settings, "LLM_MAX_TOKENS", 200)
    monkeypatch.setattr(chat_window.settings, "CHAT_MAX_TOOL_ITERATIONS", 3)
    monkeypatch.setattr(chat_window.settings, "CHAT_TOOL_ITERATION_RESERVE_TOKENS", 40)

    budget = chat_window.ChatWindowBudget.create(
        context_window=4096,
        requested_max_tokens=250,
        tool_rule_tokens=20,
    )

    assert budget.reserved_output_tokens == 410
    assert budget.tool_overhead_tokens == 140
    assert budget.prompt_budget_tokens == 3546
    assert budget.max_input_tokens == 3686


def test_tool_result_message_obeys_configured_complete_message_limit(monkeypatch) -> None:
    monkeypatch.setattr(chat_window.settings, "LLM_MAX_TOKENS", 200)
    monkeypatch.setattr(chat_window.settings, "CHAT_MAX_TOOL_ITERATIONS", 3)
    monkeypatch.setattr(chat_window.settings, "CHAT_TOOL_ITERATION_RESERVE_TOKENS", 40)
    monkeypatch.setattr(chat_window.settings, "CHAT_TOOL_RESULT_MAX_TOKENS", 100)

    budget = chat_window.ChatWindowBudget.create(
        context_window=4096,
        requested_max_tokens=150,
        tool_rule_tokens=20,
    )
    message = budget.tool_result_message("read_file", "x" * 10000)

    assert count_message_tokens([{"role": message.role, "content": message.content}]) <= 100
    assert "TOOL RESULT: read_file" in message.content
    assert "NEXT STEP" in message.content


def test_multiple_tool_results_share_one_iteration_reserve(monkeypatch) -> None:
    monkeypatch.setattr(chat_window.settings, "LLM_MAX_TOKENS", 200)
    monkeypatch.setattr(chat_window.settings, "CHAT_MAX_TOOL_ITERATIONS", 3)
    monkeypatch.setattr(chat_window.settings, "CHAT_TOOL_ITERATION_RESERVE_TOKENS", 40)
    monkeypatch.setattr(chat_window.settings, "CHAT_TOOL_RESULT_MAX_TOKENS", 40)

    budget = chat_window.ChatWindowBudget.create(
        context_window=1000,
        requested_max_tokens=150,
        tool_rule_tokens=20,
    )
    messages = [
        budget.tool_result_message("read_file", "x" * 10000, result_count=2),
        budget.tool_result_message("grep_files", "y" * 10000, result_count=2),
    ]

    total = sum(count_message_tokens([{"role": message.role, "content": message.content}]) for message in messages)
    assert total <= 40


def test_fit_messages_never_exceeds_tiny_message_overhead(monkeypatch) -> None:
    from backend.app.services.intelligence.llm.provider import LLMMessage

    monkeypatch.setattr(chat_window.settings, "LLM_MAX_TOKENS", 200)
    monkeypatch.setattr(chat_window.settings, "CHAT_MAX_TOOL_ITERATIONS", 3)
    monkeypatch.setattr(chat_window.settings, "CHAT_TOOL_ITERATION_RESERVE_TOKENS", 40)
    monkeypatch.setattr(chat_window.settings, "CHAT_TOOL_RESULT_MAX_TOKENS", 40)

    budget = chat_window.ChatWindowBudget.create(
        context_window=203,
        requested_max_tokens=150,
        tool_rule_tokens=20,
    )
    fitted = budget.fit_messages(
        [
            LLMMessage(role="system", content=""),
            LLMMessage(role="user", content=""),
        ]
    )

    assert (
        count_message_tokens([{"role": message.role, "content": message.content} for message in fitted])
        <= budget.max_input_tokens
    )


def test_fit_messages_counts_complete_tool_messages_and_keeps_newest_result(monkeypatch) -> None:
    from backend.app.services.intelligence.llm.provider import LLMMessage

    monkeypatch.setattr(chat_window.settings, "LLM_MAX_TOKENS", 200)
    monkeypatch.setattr(chat_window.settings, "CHAT_MAX_TOOL_ITERATIONS", 3)
    monkeypatch.setattr(chat_window.settings, "CHAT_TOOL_ITERATION_RESERVE_TOKENS", 40)
    monkeypatch.setattr(chat_window.settings, "CHAT_TOOL_RESULT_MAX_TOKENS", 100)

    budget = chat_window.ChatWindowBudget.create(
        context_window=1000,
        requested_max_tokens=150,
        tool_rule_tokens=20,
    )
    messages = [
        LLMMessage(role="system", content="SYSTEM" * 20),
        LLMMessage(role="user", content="OLD USER CONTEXT" * 500),
        LLMMessage(role="user", content="CURRENT QUESTION"),
        LLMMessage(role="user", content="TOOL RESULT: newest\n" + "result " * 200),
    ]

    fitted = budget.fit_messages(messages)

    assert (
        count_message_tokens([{"role": message.role, "content": message.content} for message in fitted])
        <= budget.max_input_tokens
    )
    assert fitted[0].content == messages[0].content
    assert "TOOL RESULT: newest" in fitted[-1].content
