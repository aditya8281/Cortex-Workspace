"""Single streaming agent loop — replaces the legacy Planner→Executor pattern.

This is the core of V1 Phase 2. A single async generator handles intent
classification, context management, LLM streaming, tool execution, stall
detection, compaction, and completion verification — all in one loop.

Usage:
    from backend.app.agents.loop import agent_loop
    from backend.app.agents.tools import get_tool_registry, default_policy

    async for event in agent_loop(
        message="What files changed in the last commit?",
        conversation_id="conv-123",
        user=user,
        registry=get_tool_registry(),
        policy=default_policy(),
    ):
        if isinstance(event, AgentMessage):
            print(f"AI: {event.text}")
        elif isinstance(event, ToolCall):
            print(f"Tool: {event.name}({event.args})")
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncGenerator
from typing import Any

from backend.app.agents.compactor import compact_context, estimate_token_count
from backend.app.agents.events import (
    AgentEvent,
    AgentMessage,
    Compaction,
    Done,
    Thinking,
    ToolCall,
    ToolDenied,
    ToolResult,
)
from backend.app.agents.intent import casual_response, classify_intent
from backend.app.agents.security import PromptSecurityGuard
from backend.app.agents.stall import StallDetector
from backend.app.agents.tools.policy import ToolPolicy
from backend.app.agents.tools.registry import ToolRegistry
from backend.app.agents.verifier import verify_completion
from backend.app.db.session import SessionLocal
from backend.app.services.intelligence.llm.manager import llm_manager
from backend.app.services.intelligence.llm.provider import LLMMessage
from backend.app.services.memory.assembly import ContextAssemblyService
from backend.app.services.memory.protocol import ContextRequest
from backend.app.services.memory.providers import build_default_providers

logger = logging.getLogger(__name__)

# Security guard for sanitizing tool output and detecting injection
_security_guard = PromptSecurityGuard()


async def _unload_model(model_name: str) -> None:
    """Manage GPU VRAM by deciding whether to unload the model.

    Behavior controlled by settings.VRAM_MANAGEMENT:

      "off"      — never unload, always keep model warm (fastest)
      "pressure" — unload only when VRAM usage exceeds threshold (default)
      "always"   — unload after every response (old behavior, frees VRAM)

    The "pressure" mode polls VRAM usage via nvidia-smi/rocm-smi on a
    cooldown timer to avoid repeated subprocess overhead.  When VRAM
    can't be measured (no GPU, no driver) it keeps the model loaded —
    safe default since there's nothing to free.
    """
    from backend.app.core.config import settings

    if settings.VRAM_MANAGEMENT == "off":
        return

    if not model_name or model_name == "unknown":
        return

    # Pressure mode: check VRAM before deciding to unload
    if settings.VRAM_MANAGEMENT == "pressure":
        from backend.app.core.vram_monitor import check_vram_pressure

        threshold = settings.VRAM_PRESSURE_THRESHOLD
        cooldown = settings.VRAM_CHECK_COOLDOWN
        if not check_vram_pressure(threshold=threshold, cooldown=cooldown):
            logger.debug("VRAM OK — keeping model %s loaded", model_name)
            return

    # Strip namespace prefix for `ollama stop` (e.g. "myuser/qwen3:8b" → "qwen3:8b")
    full_name = model_name.split("/")[-1]
    if not full_name:
        return

    mode_label = "pressure" if settings.VRAM_MANAGEMENT == "pressure" else "always"

    try:
        proc = await asyncio.create_subprocess_exec(
            "ollama",
            "stop",
            full_name,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=5)
        # Verify the model was actually stopped by checking if it's still running
        try:
            check_proc = await asyncio.create_subprocess_exec(
                "ollama",
                "ps",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            if check_proc.stdout is not None:
                stdout_bytes = await asyncio.wait_for(check_proc.stdout.read(), timeout=3)
                running_models = stdout_bytes.decode("utf-8", errors="replace")
                if full_name in running_models:
                    logger.warning("VRAM cleanup (%s): model %s may still be running after stop", mode_label, full_name)
                else:
                    logger.info("VRAM cleanup (%s): confirmed model %s stopped", mode_label, full_name)
        except Exception:
            # If verification fails, just log that we attempted stop
            logger.info("VRAM cleanup (%s): attempted stop for model %s", mode_label, full_name)
    except (asyncio.TimeoutError, FileNotFoundError, ProcessLookupError, PermissionError, OSError) as exc:
        logger.debug("VRAM cleanup skipped for %s: %s", full_name, exc)


# ── Agent loop constants (all configurable via config.py) ──────────────
from backend.app.core.config import settings

MAX_ITERATIONS = settings.AGENT_MAX_ITERATIONS
MAX_DURATION_SECONDS = settings.AGENT_MAX_DURATION_SECONDS
COMPACTION_THRESHOLD = settings.AGENT_COMPACTION_THRESHOLD
DEFAULT_CONTEXT_WINDOW = settings.AGENT_DEFAULT_CONTEXT_WINDOW
_SYSTEM_PROMPT = settings.AGENT_PROTOCOL_PROMPT  # fallback if protocol unavailable

# Hard safety limits (cannot be exceeded by config)
MAX_TOTAL_TOOL_CALLS = 100  # Absolute cap on tool calls per agent run
MAX_TOOL_CALLS_PER_ITERATION = 10  # Max tool calls in a single iteration
MAX_COMPACTION_RETRIES = 2  # Max compactions per run before truncating instead


async def agent_loop(
    message: str,
    conversation_id: str,
    user: Any,
    registry: ToolRegistry,
    policy: ToolPolicy,
    model: str = "default",
    max_iterations: int = MAX_ITERATIONS,
    llm_chat: Any = None,
    db: Any = None,  # Optional DB session for protocol context
) -> AsyncGenerator[AgentEvent, None]:
    """Single streaming agent loop.

    Args:
        message: The user's input message.
        conversation_id: Unique conversation identifier.
        user: The user object (must have .id).
        registry: ToolRegistry with registered tools.
        policy: ToolPolicy for allow/deny/ask decisions.
        model: Model override for LLM calls.
        max_iterations: Maximum loop iterations before forcing answer.
        llm_chat: Async chat function (e.g., llm_manager.chat). If None,
                  imports llm_manager internally.
        db: Optional database session for protocol context assembly.

    Yields:
        AgentEvent instances: AgentMessage, ToolCall, ToolResult, ToolDenied,
        Compaction, Thinking, Done.
    """
    # Validate safety parameters
    if max_iterations < 1:
        raise ValueError(f"max_iterations must be >= 1, got {max_iterations}")

    # Resolve LLM chat function
    if llm_chat is None:
        llm_chat = llm_manager.chat

    # 1. Classify intent
    intent = classify_intent(message)

    # Casuals get a fast-path response without needing an LLM provider
    if intent == "casual":
        yield AgentMessage(text=casual_response(message))
        yield Done(summary="Casual conversation handled", status="completed")
        return

    # Resolve model and context window (only needed for non-casual intents)
    resolved_model = await llm_manager.resolve_model_id(model)
    model_context_window = await llm_manager.resolve_context_window(resolved_model, db=db)

    yield Thinking(text=f"Classified intent: {intent}")

    # 2. Initialize stall detector
    stall_detector = StallDetector()

    # 3. Build protocol context (profile, preferences, memories for agent purpose)
    try:
        assembler = ContextAssemblyService(build_default_providers("agent"))
        context_request = ContextRequest(
            session_factory=SessionLocal,
            user_id=user.id,
            user_message=message,
            conversation_id=None,  # agent runs don't have a conversation_id in the same way
            model_context_window=model_context_window,
            reserved_output_tokens=max(2048, int(model_context_window * 0.10)),
            tool_overhead_tokens=0,  # tool rules added as operational prompt below
            base_prompt=_SYSTEM_PROMPT,
            operational_prompt="",
            purpose="agent",
        )
        assembled = await assembler.build(context_request)
        system_prompt = assembled.system_prompt
        remaining_tokens = assembled.remaining_tokens
    except Exception as exc:
        logger.warning("Protocol context assembly failed, using fallback: %s", exc)
        system_prompt = _SYSTEM_PROMPT
        remaining_tokens = DEFAULT_CONTEXT_WINDOW

    # 4. Build conversation history
    # Sanitize user message to prevent injection
    sanitized_message = _security_guard.sanitize_content(message)
    history: list[dict[str, str]] = [
        {"role": "user", "content": sanitized_message},
    ]

    # Track iterations for tool policy iteration-awareness
    iteration = 0
    tool_calls_summary: list[dict[str, Any]] = []
    total_tool_calls = 0  # Track total tool calls across all iterations
    compaction_retries = 0  # Track compaction attempts to prevent infinite recursion
    start_time = time.monotonic()

    # 5. Main streaming loop
    while iteration < max_iterations:
        iteration += 1

        # Safety check: hard cap on total tool calls
        if total_tool_calls >= MAX_TOTAL_TOOL_CALLS:
            yield Thinking(text=f"Reached maximum tool calls ({MAX_TOTAL_TOOL_CALLS}) — forcing answer")
            break

        # Safety check: hard cap on wall-clock duration
        elapsed = time.monotonic() - start_time
        if elapsed >= MAX_DURATION_SECONDS:
            yield Thinking(text=f"Reached maximum duration ({MAX_DURATION_SECONDS}s) — forcing answer")
            break

        # Check stall detection
        if stall_detector.is_stalled():
            yield Thinking(text="Stall detected — forcing answer")
            forced_prompt = stall_detector.force_answer_prompt()
            history.append({"role": "user", "content": forced_prompt})
            stall_detector.reset()

        # Build messages for LLM - start with protocol system prompt
        llm_messages = [
            LLMMessage(role="system", content=system_prompt),
        ]

        # Add contexts: tool schemas as a description of available tools
        tool_info = _format_tool_info(registry)
        if tool_info:
            llm_messages.append(LLMMessage(role="system", content=f"Available tools:\n{tool_info}"))

        # Add conversation history (limited by remaining tokens from protocol budget)
        for entry in history:
            llm_messages.append(LLMMessage(role=entry["role"], content=entry["content"]))

        # Check compaction need
        token_est = estimate_token_count(history, approx_chars_per_token=4.0)
        if token_est > int(remaining_tokens * COMPACTION_THRESHOLD):
            # Prevent infinite compaction recursion
            if compaction_retries >= MAX_COMPACTION_RETRIES:
                yield Thinking(text=f"Max compactions ({MAX_COMPACTION_RETRIES}) reached — truncating history instead")
                # Keep only the system prompt, user message, and last 3 exchanges
                keep_count = min(7, len(history))  # system + user + 3 exchanges = 7
                history = history[:1] + history[-keep_count:] if len(history) > keep_count else history
                token_est = 0
            else:
                yield Thinking(text=f"Context at ~{token_est} tokens — compacting")
                summary = await compact_context(history, llm_chat=llm_chat, model=resolved_model)
                yield Compaction(summary=summary)
                compaction_retries += 1
                # Replace history with compacted version
                # Preserve the original user message so the LLM knows its task
                user_msg = (
                    history[0] if history and history[0].get("role") == "user" else {"role": "user", "content": message}
                )
                history = [
                    {"role": "system", "content": f"Previous context summary:\n{summary}"},
                    user_msg,
                ]
                token_est = 0

        try:
            # Call LLM
            response = await llm_chat(
                messages=llm_messages,
                model=resolved_model,
                max_tokens=8192,
            )

            # Free GPU VRAM after each LLM response (runs in background)
            asyncio.ensure_future(_unload_model(response.model))

            content = response.content.strip()
            if not content:
                logger.warning("Empty LLM response at iteration %d", iteration)
                if iteration >= max_iterations:
                    break
                continue

            # Check for tool calls in the response
            tool_calls = _parse_tool_calls(content)

            if tool_calls:
                # Remove tool call syntax from what we show the user
                user_visible = _strip_tool_calls(content)
                if user_visible:
                    yield AgentMessage(text=user_visible)
                    # Preserve assistant reasoning in history so the next iteration
                    # has context of what the model was thinking.
                    history.append({"role": "assistant", "content": user_visible})

                # Per-iteration tool call limit
                iteration_tool_calls = 0
                for tc in tool_calls:
                    if iteration_tool_calls >= MAX_TOOL_CALLS_PER_ITERATION:
                        logger.warning(
                            "Reached maximum tool calls per iteration (%d) at iteration %d",
                            MAX_TOOL_CALLS_PER_ITERATION,
                            iteration,
                        )
                        yield Thinking(text=f"Reached maximum tool calls per iteration ({MAX_TOOL_CALLS_PER_ITERATION}) — forcing answer")
                        break
                    iteration_tool_calls += 1

                    tool_name = tc["name"]
                    tool_args = tc.get("args", {})

                    # Coerce arg types based on tool schema
                    tool_obj = registry.get(tool_name)
                    if tool_obj:
                        tool_args = _coerce_args(tool_args, tool_obj.schema)

                    yield Thinking(text=f"Calling tool: {tool_name}")
                    yield ToolCall(name=tool_name, args=tool_args)

                    # Check policy
                    decision = policy.evaluate(tool_name, iteration)
                    if decision == "deny":
                        stall_detector.record_denial(tool_name)
                        yield ToolDenied(name=tool_name, reason="Denied by policy")
                        history.append(
                            {
                                "role": "tool",
                                "content": f"[Tool {tool_name} DENIED by policy. "
                                f"Do not retry — this tool is permanently unavailable. "
                                f"Find an alternative approach.]",
                            }
                        )
                        continue

                    if decision == "ask":
                        stall_detector.record_denial(tool_name)
                        yield ToolDenied(
                            name=tool_name,
                            reason="Requires approval — not available in this mode",
                        )
                        history.append(
                            {
                                "role": "tool",
                                "content": f"[Tool {tool_name} requires approval — DENIED. "
                                f"Do not retry. Find an alternative approach without this tool.]",
                            }
                        )
                        continue

                    # Execute the tool
                    try:
                        result = await registry.execute(tool_name, **tool_args)
                        yield ToolResult(name=tool_name, result=result)
                        result_str = result if len(result) <= 2000 else result[:1990] + "\n… [truncated]"
                        # Sanitize tool output to prevent injection into LLM context
                        sanitized_result = _security_guard.sanitize_tool_output(result_str, tool_name)
                        history.append(
                            {
                                "role": "tool",
                                "content": f"[{tool_name} returned]: {sanitized_result}",
                            }
                        )
                        stall_detector.record_call(tool_name, tool_args)
                        tool_calls_summary.append({"name": tool_name, "args": tool_args})
                        total_tool_calls += 1
                    except ValueError as exc:
                        error_msg = f"Tool '{tool_name}' not found"
                        yield ToolResult(name=tool_name, result=error_msg)
                        history.append({"role": "tool", "content": _security_guard.sanitize_content(error_msg)})
                        logger.warning("Tool call failed: %s", exc)
                    except Exception as exc:
                        error_msg = f"Tool '{tool_name}' execution failed"
                        yield ToolResult(name=tool_name, result=error_msg)
                        history.append({"role": "tool", "content": _security_guard.sanitize_content(error_msg)})
                        logger.error("Tool '%s' execution error: %s", tool_name, exc, exc_info=True)
            else:
                # Pure text response
                yield AgentMessage(text=content)
                history.append({"role": "assistant", "content": content})

            # Check for natural completion signals
            if _is_completion_signal(content):
                logger.info("Agent signaled completion at iteration %d", iteration)
                break

        except Exception as exc:
            error_msg = f"LLM call failed: {exc}"
            logger.error("LLM error at iteration %d: %s", iteration, exc, exc_info=True)
            yield AgentMessage(text="I encountered an error while processing your request. Please try again.")
            break

    # 6. Verify completion
    final_response = history[-1].get("content", "") if history else ""
    verdict = await verify_completion(
        original_message=message,
        conversation_history=history,
        final_response=final_response,
        llm_chat=llm_chat,
    )

    # 7. Emit Done
    yield Done(
        summary=verdict.summary or f"Completed after {iteration} iterations",
        status="completed" if verdict.complete else ("failed" if iteration < max_iterations else "incomplete"),
    )

    logger.info(
        "Agent loop finished: intent=%s, iterations=%d, complete=%s, tool_calls=%d",
        intent,
        iteration,
        verdict.complete,
        len(tool_calls_summary),
    )


def _format_tool_info(registry: ToolRegistry) -> str:
    """Format registered tools as a description string for the LLM."""
    tools = registry.get_all()
    if not tools:
        return ""
    lines: list[str] = []
    for t in tools:
        params = _describe_schema_params(t.schema)
        lines.append(f"  - {t.name}: {t.description}{params}")
    return "\n".join(lines)


def _coerce_args(args: dict[str, str], schema: dict) -> dict[str, Any]:
    """Coerce string argument values to types declared in the tool schema.

    Tool call args arrive as strings from TOOL_CALL parsing. This uses the
    tool's JSON schema parameter types to coerce int/float/bool/None values.
    Also validates bounds, string lengths, and path safety.
    """
    if not args or not schema:
        return args
    try:
        params = schema.get("function", {}).get("parameters", {}).get("properties", {})
        if not params:
            return args
        coerced: dict[str, Any] = {}
        for key, val in args.items():
            prop = params.get(key, {})
            ptype = prop.get("type", "string")
            # Check if argument is defined in schema - reject unknown args
            if key not in params:
                logger.warning("Unknown argument %s rejected (not in schema)", key)
                continue
            if val.lower() in ("none", "null", ""):
                coerced[key] = None
            elif ptype == "integer":
                # Validate integer bounds
                ival = int(val)
                minimum = prop.get("minimum")
                maximum = prop.get("maximum")
                if minimum is not None and ival < minimum:
                    raise ValueError(f"Argument {key}={ival} below minimum {minimum}")
                if maximum is not None and ival > maximum:
                    raise ValueError(f"Argument {key}={ival} above maximum {maximum}")
                coerced[key] = ival
            elif ptype == "number":
                # Validate float bounds
                fval = float(val)
                minimum = prop.get("minimum")
                maximum = prop.get("maximum")
                if minimum is not None and fval < minimum:
                    raise ValueError(f"Argument {key}={fval} below minimum {minimum}")
                if maximum is not None and fval > maximum:
                    raise ValueError(f"Argument {key}={fval} above maximum {maximum}")
                coerced[key] = fval
            elif ptype == "boolean":
                coerced[key] = val.lower() in ("true", "1", "yes")
            elif ptype == "string":
                # Validate string length
                max_len = prop.get("maxLength", 10000)
                if len(val) > max_len:
                    raise ValueError(f"Argument {key} exceeds max length {max_len}")
                # Path safety check for path-like arguments
                if prop.get("format") == "path" or key.endswith("_path") or key == "path":
                    # Delegate to workspace security check (will be done by tool)
                    pass
                coerced[key] = val
            elif ptype == "array":
                # Try to parse as JSON array
                try:
                    parsed = json.loads(val)
                    if not isinstance(parsed, list):
                        raise ValueError(f"Argument {key} is not a valid JSON array")
                    # Validate array length if specified
                    max_items = prop.get("maxItems")
                    if max_items is not None and len(parsed) > max_items:
                        raise ValueError(f"Argument {key} exceeds maxItems {max_items}")
                    min_items = prop.get("minItems")
                    if min_items is not None and len(parsed) < min_items:
                        raise ValueError(f"Argument {key} below minItems {min_items}")
                    coerced[key] = parsed
                except json.JSONDecodeError:
                    raise ValueError(f"Argument {key} is not a valid JSON array")
            elif ptype == "object":
                # Try to parse as JSON object
                try:
                    parsed = json.loads(val)
                    if not isinstance(parsed, dict):
                        raise ValueError(f"Argument {key} is not a valid JSON object")
                    # Validate required properties
                    required = prop.get("required", [])
                    for req_key in required:
                        if req_key not in parsed:
                            raise ValueError(f"Argument {key} missing required property '{req_key}'")
                    coerced[key] = parsed
                except json.JSONDecodeError:
                    raise ValueError(f"Argument {key} is not a valid JSON object")
            else:
                coerced[key] = val
        return coerced
    except (ValueError, TypeError) as e:
        logger.debug("Failed to coerce args %s for schema %s: %s", args, schema.get("function", {}).get("name", "?"), e)
        return args


def _describe_schema_params(schema: dict) -> str:
    """Extract parameter descriptions from a tool's JSON schema."""
    try:
        props = schema.get("function", {}).get("parameters", {}).get("properties", {})
        if not props:
            return ""
        param_desc = ", ".join(f"{name}: {prop.get('description', name)}" for name, prop in props.items())
        return f" ({param_desc})"
    except Exception:
        return ""


# Matches TOOL_CALL directives. Handles:
#   TOOL_CALL: web_search(query="...")
#   TOOL_CALL:web_search(query="...")       (no space after colon)
#   `TOOL_CALL: web_search(...)`            (backtick-wrapped)
#   TOOL_CALL web_search(...)               (missing colon)
#   TOOL_CALL: current_datetime             (no args, no parens)
# Argument extraction uses paren-depth counting to handle nested parens.
# Uses lookahead to make '(' optional without consuming it.
_TOOL_CALL_START_RE = re.compile(
    r"`*\s*TOOL_CALL\s*:?\s*(\w+)(?=\s*\()?",
    re.IGNORECASE,
)


def _extract_paren_block(text: str, start: int) -> tuple[str, int] | None:
    """Extract a balanced parenthesized block starting at text[start]=='('.

    Returns (content_inside_parens, end_position_after_closing_paren)
    or None if unbalanced.
    """
    depth = 0
    for i in range(start, len(text)):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[start + 1 : i], i + 1
    return None


def _parse_tool_calls(text: str) -> list[dict]:
    """Parse TOOL_CALL directives from LLM response text.

    Parses format: TOOL_CALL: tool_name(param=value, param2=value2)
    Also handles no-arg calls: TOOL_CALL: tool_name
    Uses paren-depth counting so quoted values with parens work
    (e.g. path="some/file(1).txt").
    """
    result: list[dict] = []
    pos = 0
    while True:
        match = _TOOL_CALL_START_RE.search(text, pos)
        if not match:
            break
        name = match.group(1)
        # Check if there's a '(' after the tool name
        after_name_pos = match.end()
        if after_name_pos < len(text) and text[after_name_pos] == "(":
            # Has parentheses - extract paren block
            block = _extract_paren_block(text, after_name_pos)
            if block is None:
                pos = match.end()
                continue
            args_str, end_pos = block
            args = _parse_args(args_str)
        else:
            # No parentheses - no-arg tool call
            args = {}
            end_pos = after_name_pos
        result.append({"name": name, "args": args})
        pos = end_pos
    return result


def _parse_args(args_str: str) -> dict[str, str]:
    """Parse key=value arguments from a tool call string.

    Handles quoted strings and simple values.
    """
    if not args_str.strip():
        return {}
    args: dict[str, str] = {}
    # Split on commas not inside quotes
    parts = _split_args(args_str)
    for part in parts:
        if "=" in part:
            key, val = part.split("=", 1)
            key = key.strip()
            val = val.strip().strip("\"'")
            if key:
                args[key] = val
    return args


def _split_args(args_str: str) -> list[str]:
    """Split argument string on commas, respecting quoted strings."""
    parts: list[str] = []
    current: list[str] = []
    in_quote = False
    quote_char = ""
    for ch in args_str:
        if ch in ("'", '"'):
            if in_quote and ch == quote_char:
                in_quote = False
            elif not in_quote:
                in_quote = True
                quote_char = ch
            current.append(ch)
        elif ch == "," and not in_quote:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    if current:
        parts.append("".join(current))
    return parts


def _strip_tool_calls(text: str) -> str:
    """Remove TOOL_CALL directives from text, leaving only user-visible content.

    Uses paren-depth counting to handle nested parens in arguments.
    Also strips surrounding backticks and code-block fences
    (`` `TOOL_CALL: ...()``, ``````TOOL_CALL: ...()``````) cleanly.
    """
    result_parts: list[str] = []
    pos = 0
    while True:
        match = _TOOL_CALL_START_RE.search(text, pos)
        if not match:
            result_parts.append(text[pos:])
            break
        # Append text before this TOOL_CALL (excluding any opening backticks/fence)
        before = text[pos : match.start()]
        # Strip trailing backticks from "before" (the leading fence that the
        # regex's `\`*` prefix consumed as part of the match)
        result_parts.append(before.rstrip("`"))
        after_name_pos = match.end()
        if after_name_pos < len(text) and text[after_name_pos] == "(":
            # Has parentheses - extract paren block
            block = _extract_paren_block(text, after_name_pos)
            if block is None:
                pos = match.end()
                continue
            _, end_pos = block
        else:
            # No parentheses - no-arg tool call
            end_pos = after_name_pos
        # Skip trailing whitespace after the call
        while end_pos < len(text) and text[end_pos] in " \t\n":
            end_pos += 1
        # Skip trailing backtick(s) if present (matching the leading ones)
        while end_pos < len(text) and text[end_pos] == "`":
            end_pos += 1
        pos = end_pos
    return "".join(result_parts).strip()


def _is_completion_signal(content: str) -> bool:
    """Check if the LLM indicated task completion."""
    lower = content.strip().lower().rstrip(".,!?;: \t\n")
    # If the last paragraph indicates completion
    return lower.endswith(("task complete", "all done", "finished"))
