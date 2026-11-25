"""Memory Context Protocol contract.

The protocol is intentionally small: providers return one context block and an
assembler owns ordering, budgeting, and prompt rendering.  A provider must not
mutate a prompt or raise into the caller.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from sqlalchemy.orm import Session


@dataclass(frozen=True)
class ContextRequest:
    """Inputs needed to assemble user context for one LLM turn."""

    session_factory: Callable[[], Session]
    user_id: int
    user_message: str
    conversation_id: int | None = None
    repo_id: int | None = None
    model_context_window: int = 8192
    reserved_output_tokens: int = 2048
    tool_overhead_tokens: int = 0
    base_prompt: str = ""
    operational_prompt: str = ""
    purpose: str = "chat"

    @property
    def budget_tokens(self) -> int:
        """Tokens available for prompt content after fixed reserves."""

        return max(
            0,
            self.model_context_window - self.reserved_output_tokens - self.tool_overhead_tokens,
        )


@dataclass
class ContextBlock:
    """One provider's contribution to the assembled context."""

    provider: str
    title: str
    text: str
    tokens: int
    priority: int
    items: list[dict[str, Any]] = field(default_factory=list)


@runtime_checkable
class ContextProvider(Protocol):
    """Contract implemented by context providers."""

    name: str
    priority: int

    async def provide(self, request: ContextRequest) -> ContextBlock | None:
        """Return a block, or ``None`` when this provider has no content."""


@dataclass
class AssembledContext:
    """Final context plus an observable budget report."""

    system_prompt: str
    blocks: list[ContextBlock]
    total_tokens: int
    fixed_tokens: int
    budget_tokens: int
    remaining_tokens: int
    budget: dict[str, int]
    dropped: list[str]
    adaptation_instruction: str
