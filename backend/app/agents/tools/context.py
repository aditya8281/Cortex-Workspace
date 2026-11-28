"""Context variables for per-request agent execution state."""

from __future__ import annotations

import contextvars

from backend.app.core.config import settings

# Context variable for the agent workspace root.
# This is set per-request to avoid race conditions when multiple
# concurrent requests modify the global environment variable.
agent_workspace_root: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "agent_workspace_root", default=None
)


def get_agent_workspace_root() -> str:
    """Get the agent workspace root for the current request context.

    Falls back to config/env/default if not set in context.
    """
    # Check context variable first
    ctx_root = agent_workspace_root.get()
    if ctx_root:
        return ctx_root

    # Fall back to config
    if settings.AGENT_WORKSPACE_ROOT:
        return settings.AGENT_WORKSPACE_ROOT

    # Fall back to environment
    import os
    env_root = os.environ.get("AGENT_WORKSPACE")
    if env_root:
        return env_root
    env_root = os.environ.get("CORTEX_ROOT")
    if env_root:
        return env_root

    # Default: current working directory (works in tests and development)
    # Falls back to ~/.cortex-agent-workspace if cwd is unavailable
    try:
        return os.getcwd()
    except Exception:
        return os.path.join(os.path.expanduser("~"), ".cortex-agent-workspace")


def set_agent_workspace_root(root: str | None) -> contextvars.Token[str | None]:
    """Set the agent workspace root for the current request context.

    Returns a token that can be used to reset the context variable.
    """
    return agent_workspace_root.set(root)


def reset_agent_workspace_root(token: contextvars.Token[str | None]) -> None:
    """Reset the agent workspace root to its previous value."""
    agent_workspace_root.reset(token)
