"""Model-aware budgeting for the chat tool loop."""

from __future__ import annotations

import math
from dataclasses import dataclass

from backend.app.agents.token_counter import count_message_tokens
from backend.app.core.config import settings
from backend.app.services.intelligence.llm.provider import LLMMessage

# The protocol prompt (personality, tool rules, memory context) must always
# fit inside the model's window.
MIN_PROTOCOL_PROMPT_TOKENS = 2048

DEFAULT_TOOL_NEXT_STEP = (
    "Answer the user's question using this result. Do not call another tool "
    "unless you are certain more information is needed."
)


@dataclass(frozen=True)
class ChatWindowBudget:
    """One chat turn's context and output reservation."""

    context_window: int
    reserved_output_tokens: int
    tool_overhead_tokens: int
    tool_result_max_tokens: int
    tool_iteration_reserve_tokens: int

    @classmethod
    def create(
        cls,
        *,
        context_window: int,
        requested_max_tokens: int,
        tool_rule_tokens: int,
        max_tool_iterations: int | None = None,
    ) -> ChatWindowBudget:
        """Build a budget from model metadata and chat configuration.

        The protocol prompt (personality, tool rules, memory) must always fit:
        if the model's window is too small for the reserved output plus the
        tool-iteration reserve, the iteration reserve is reduced rather than
        the prompt being dropped. Dropping it leaves the model with no
        instructions at all — it stops calling tools and stops using memory.
        """
        window = max(0, int(context_window))
        reserved_output_tokens = max(
            int(requested_max_tokens),
            int(settings.LLM_MAX_TOKENS),
            math.ceil(window * 0.10),
        )
        iterations = int(settings.CHAT_MAX_TOOL_ITERATIONS) if max_tool_iterations is None else int(max_tool_iterations)
        iteration_reserve = max(0, int(settings.CHAT_TOOL_ITERATION_RESERVE_TOKENS))
        tool_overhead_tokens = max(0, int(tool_rule_tokens)) + (max(0, iterations) * iteration_reserve)

        # Keep room for the protocol prompt.
        available_for_prompt = window - reserved_output_tokens - tool_overhead_tokens
        if available_for_prompt < MIN_PROTOCOL_PROMPT_TOKENS:
            max_overhead = max(0, window - reserved_output_tokens - MIN_PROTOCOL_PROMPT_TOKENS)
            iteration_budget = max(0, max_overhead - int(tool_rule_tokens))
            if iterations > 0 and iteration_budget > 0:
                iteration_reserve = min(iteration_reserve, iteration_budget // iterations)
            else:
                iterations = 0
                iteration_reserve = 0
            tool_overhead_tokens = min(tool_overhead_tokens, max_overhead)

        return cls(
            context_window=window,
            reserved_output_tokens=reserved_output_tokens,
            tool_overhead_tokens=tool_overhead_tokens,
            tool_result_max_tokens=min(
                max(0, int(settings.CHAT_TOOL_RESULT_MAX_TOKENS)),
                iteration_reserve,
            ),
            tool_iteration_reserve_tokens=iteration_reserve,
        )

    def tool_result_message(
        self,
        tool_name: str,
        result: str,
        *,
        next_step: str = DEFAULT_TOOL_NEXT_STEP,
        result_count: int = 1,
    ) -> LLMMessage:
        """Build one complete tool-result message within its token limit."""
        result_limit = min(
            self.tool_result_max_tokens,
            self.tool_iteration_reserve_tokens // max(1, result_count),
        )
        prefix = f"── TOOL RESULT: {tool_name} ──\n"
        suffix = f"\n── END TOOL RESULT ──\n\n[NEXT STEP: {next_step}]"
        content = f"{prefix}{result}{suffix}"
        if self._message_tokens(content) <= result_limit:
            return LLMMessage(role="user", content=content)

        if result_limit <= 0:
            return LLMMessage(role="user", content="")

        low = 0
        high = len(result)
        while low < high:
            middle = (low + high + 1) // 2
            candidate = f"{prefix}{result[:middle]}{suffix}"
            if self._message_tokens(candidate) <= result_limit:
                low = middle
            else:
                high = middle - 1

        content = f"{prefix}{result[:low]}{suffix}"
        if self._message_tokens(content) > result_limit:
            content = self._truncate_content(content, result_limit)
        return LLMMessage(role="user", content=content)

    def fit_messages(self, messages: list[LLMMessage]) -> list[LLMMessage]:
        """Fit complete LLM messages into the input window.

        Old history is removed first. The protocol system prompt, newest
        request, and newest tool result remain protected whenever possible.
        """
        fitted = list(messages)
        if self.max_input_tokens < 2:
            return []
        if not fitted or self._messages_tokens(fitted) <= self.max_input_tokens:
            return fitted

        protected = self._protected_indices(fitted)
        while self._messages_tokens(fitted) > self.max_input_tokens:
            candidates = [index for index in range(len(fitted)) if index not in protected]
            if not candidates:
                break
            fitted.pop(candidates[0])

        if self._messages_tokens(fitted) <= self.max_input_tokens:
            return fitted

        truncation_order = self._truncation_order(fitted)
        for index in truncation_order:
            message = fitted[index]
            others = self._messages_tokens(
                [candidate for candidate_index, candidate in enumerate(fitted) if candidate_index != index]
            )
            allowance = max(0, self.max_input_tokens - others)
            truncated = self._truncate_content(message.content, allowance, message.role)
            if truncated != message.content:
                fitted[index] = LLMMessage(role=message.role, content=truncated)
                if self._messages_tokens(fitted) <= self.max_input_tokens:
                    return fitted

        if self._messages_tokens(fitted) <= self.max_input_tokens:
            return fitted

        preferred = next(
            (
                message
                for message in reversed(fitted)
                if not self._is_protocol_system(message) and not self._is_tool_result(message)
            ),
            None,
        )
        if preferred is not None and self._messages_tokens([preferred]) <= self.max_input_tokens:
            return [preferred]
        # Always try to keep the system prompt if possible
        system_idx = next(
            (index for index, message in enumerate(fitted) if self._is_protocol_system(message)),
            None,
        )
        if system_idx is not None and self._messages_tokens([fitted[system_idx]]) <= self.max_input_tokens:
            return [fitted[system_idx]]
        for message in reversed(fitted):
            if self._messages_tokens([message]) <= self.max_input_tokens:
                return [message]
        return []

    @classmethod
    def _messages_tokens(cls, messages: list[LLMMessage]) -> int:
        return count_message_tokens([{"role": message.role, "content": message.content} for message in messages])

    @staticmethod
    def _is_protocol_system(message: LLMMessage) -> bool:
        return message.role == "system"

    @staticmethod
    def _is_tool_result(message: LLMMessage) -> bool:
        return "── TOOL RESULT:" in message.content

    @classmethod
    def _protected_indices(cls, messages: list[LLMMessage]) -> set[int]:
        protected: set[int] = set()
        system_index = next(
            (index for index, message in enumerate(messages) if cls._is_protocol_system(message)),
            None,
        )
        if system_index is not None:
            protected.add(system_index)
        if messages and not cls._is_protocol_system(messages[-1]):
            protected.add(len(messages) - 1)
        request_index = next(
            (
                index
                for index in range(len(messages) - 1, -1, -1)
                if messages[index].role != "system" and not cls._is_tool_result(messages[index])
            ),
            None,
        )
        if request_index is not None:
            protected.add(request_index)
        return protected

    @classmethod
    def _truncation_order(cls, messages: list[LLMMessage]) -> list[int]:
        tool_results = [index for index, message in enumerate(messages) if cls._is_tool_result(message)]
        other_messages = [
            index
            for index, message in enumerate(messages)
            if index not in tool_results and not cls._is_protocol_system(message)
        ]
        system_messages = [index for index, message in enumerate(messages) if cls._is_protocol_system(message)]
        return tool_results + other_messages + system_messages

    @staticmethod
    def _message_tokens(content: str, role: str = "user") -> int:
        return count_message_tokens([{"role": role, "content": content}])

    @classmethod
    def _truncate_content(cls, content: str, max_tokens: int, role: str = "user") -> str:
        if max_tokens <= 0 or not content:
            return ""
        low = 0
        high = len(content)
        while low < high:
            middle = (low + high + 1) // 2
            if cls._message_tokens(content[:middle], role) <= max_tokens:
                low = middle
            else:
                high = middle - 1
        return content[:low].rstrip()

    @property
    def prompt_budget_tokens(self) -> int:
        """Tokens available for fixed context, providers, and history."""
        return max(
            0,
            self.context_window - self.reserved_output_tokens - self.tool_overhead_tokens,
        )

    @property
    def max_input_tokens(self) -> int:
        """Maximum complete input-message tokens before output generation."""
        return max(0, self.context_window - self.reserved_output_tokens)
