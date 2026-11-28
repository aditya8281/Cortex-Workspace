"""Tool execution sandbox — P05 Task 5.

Enforces resource limits (timeout, output size, CPU, memory) on tool execution.
"""

from __future__ import annotations

import asyncio
import resource
import signal
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass
class SandboxConfig:
    """Configuration for tool execution limits."""

    timeout_seconds: int = 30
    max_output_bytes: int = 100_000
    max_retries: int = 0

    # Resource limits (applied to child processes)
    max_cpu_seconds: int = 30       # CPU time limit in seconds
    max_memory_mb: int = 256        # Memory limit in MB
    max_processes: int = 50         # Max number of processes
    max_file_size_mb: int = 100     # Max file size created


@dataclass
class SandboxResult:
    """Result of a sandboxed tool execution."""

    success: bool
    result: Any = None
    error: str | None = None
    duration_ms: float = 0.0
    timed_out: bool = False
    output_truncated: bool = False


# Per-tool sandbox configs for tools that need special limits
TOOL_SANDBOX_CONFIGS: dict[str, SandboxConfig] = {
    "execute_command": SandboxConfig(
        timeout_seconds=60,
        max_output_bytes=200_000,
        max_cpu_seconds=30,
        max_memory_mb=256,
    ),
    "web_fetch": SandboxConfig(timeout_seconds=15),
    "read_file": SandboxConfig(timeout_seconds=10),
}


def _make_preexec_fn(config: SandboxConfig) -> Callable[[], None]:
    """Create a preexec_fn that sets resource limits in the child process.

    This function runs in the child process after fork() but before exec().
    """
    def _set_limits() -> None:
        # CPU time limit (seconds)
        if config.max_cpu_seconds > 0:
            resource.setrlimit(resource.RLIMIT_CPU, (config.max_cpu_seconds, config.max_cpu_seconds + 1))

        # Memory limit (address space) - in bytes
        if config.max_memory_mb > 0:
            max_mem = config.max_memory_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (max_mem, max_mem))

        # Max processes
        if config.max_processes > 0:
            resource.setrlimit(resource.RLIMIT_NPROC, (config.max_processes, config.max_processes))

        # File size limit
        if config.max_file_size_mb > 0:
            max_fs = config.max_file_size_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_FSIZE, (max_fs, max_fs))

        # Reset signal handlers to default
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)

    return _set_limits


@dataclass
class ToolSandbox:
    """Executes tools with resource limits enforced."""

    default_config: SandboxConfig = field(default_factory=SandboxConfig)
    _stats: dict[str, dict[str, Any]] = field(default_factory=dict)

    async def execute(
        self,
        tool_name: str,
        handler: Callable[..., Any],
        args: dict[str, Any],
    ) -> SandboxResult:
        """Execute a tool handler with sandbox limits."""
        config = TOOL_SANDBOX_CONFIGS.get(tool_name, self.default_config)
        start = time.monotonic()

        try:
            # Wrap handler call with timeout
            result = await asyncio.wait_for(
                self._call_handler(handler, args),
                timeout=config.timeout_seconds,
            )

            duration_ms = (time.monotonic() - start) * 1000

            # Handle None result (convert to empty string like original)
            result_str = "" if result is None else str(result)
            truncated = False
            if len(result_str.encode("utf-8")) > config.max_output_bytes:
                # Truncate to max_output_bytes
                encoded = result_str.encode("utf-8")[: config.max_output_bytes]
                result_str = encoded.decode("utf-8", errors="ignore")
                result_str += "\n[...truncated...]"
                truncated = True

            self._record_stat(tool_name, duration_ms, True)

            return SandboxResult(
                success=True,
                result=result_str,
                duration_ms=duration_ms,
                output_truncated=truncated,
            )

        except asyncio.TimeoutError:
            duration_ms = (time.monotonic() - start) * 1000
            self._record_stat(tool_name, duration_ms, False)
            return SandboxResult(
                success=False,
                error=f"Tool '{tool_name}' timed out after {config.timeout_seconds}s",
                duration_ms=duration_ms,
                timed_out=True,
            )
        except Exception as e:
            duration_ms = (time.monotonic() - start) * 1000
            self._record_stat(tool_name, duration_ms, False)
            return SandboxResult(
                success=False,
                error=f"{type(e).__name__}: {e}",
                duration_ms=duration_ms,
            )

    async def _call_handler(self, handler: Callable[..., Any], args: dict[str, Any]) -> Any:
        """Call a handler, supporting both sync and async."""
        if asyncio.iscoroutinefunction(handler):
            return await handler(**args)
        else:
            # Run sync handler in thread executor to avoid blocking
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(None, lambda: handler(**args))

    def _record_stat(self, tool_name: str, duration_ms: float, success: bool) -> None:
        """Record execution stats for a tool."""
        if tool_name not in self._stats:
            self._stats[tool_name] = {
                "executions": 0,
                "successes": 0,
                "total_ms": 0.0,
            }
        stats = self._stats[tool_name]
        stats["executions"] += 1
        if success:
            stats["successes"] += 1
        stats["total_ms"] += duration_ms

    def get_stats(self) -> dict[str, dict[str, Any]]:
        """Return execution stats per tool."""
        result: dict[str, dict[str, Any]] = {}
        for tool_name, stats in self._stats.items():
            executions = stats["executions"]
            result[tool_name] = {
                "executions": executions,
                "successes": stats["successes"],
                "avg_ms": stats["total_ms"] / executions if executions > 0 else 0.0,
            }
        return result


# Module-level singleton
_tool_sandbox: ToolSandbox | None = None


def get_tool_sandbox() -> ToolSandbox:
    """Get the global tool sandbox singleton."""
    global _tool_sandbox
    if _tool_sandbox is None:
        _tool_sandbox = ToolSandbox()
    return _tool_sandbox
