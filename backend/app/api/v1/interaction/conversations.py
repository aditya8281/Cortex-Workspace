from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.core.db import get_current_user, get_db
from backend.app.core.logging import copy_request_id_context, restore_request_id_context
from backend.app.models.interaction.conversation import Conversation
from backend.app.models.interaction.user import User
from backend.app.services.interaction.stream_manager import stream_manager
from backend.app.services.memory.conversation_index import schedule_conversation_index
from backend.app.services.memory.extraction import schedule_memory_extraction
from backend.app.services.memory.preferences import PreferenceLearner

logger = logging.getLogger(__name__)
from backend.app.schemas.interaction.conversation import (
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationMessageResponse,
    ConversationResponse,
    CreateConversationRequest,
    SendMessageRequest,
)
from backend.app.services.interaction.conversation import (
    ConversationService,
    estimate_tokens,
)

router = APIRouter()


def _get_svc(db: Session, user_id: int) -> ConversationService:
    """Get a ConversationService with filesystem workspace attached.

    Every endpoint that creates/reads/modifies conversations uses this.
    The workspace enables dual-write (DB + filesystem) automatically.
    """
    try:
        from backend.app.services.storage.factory import get_user_workspace

        ws = get_user_workspace(user_id, db)
        return ConversationService(db, workspace=ws)
    except Exception as exc:
        logger.debug("Workspace unavailable, DB-only mode: %s", exc)
        return ConversationService(db)


# Timeout for waiting on user tool approval (seconds, from config.py)
_APPROVAL_TIMEOUT = settings.CHAT_APPROVAL_TIMEOUT


async def _wait_for_approval(conversation_id: int, call_id: str) -> bool:
    """Wait for user to approve or deny a tool call.

    Creates a future in the stream manager. The approval endpoint resolves it.
    Times out after _APPROVAL_TIMEOUT seconds (denies by default).
    """
    future = stream_manager.create_approval_future(conversation_id, call_id)
    try:
        return await asyncio.wait_for(future, timeout=_APPROVAL_TIMEOUT)
    except asyncio.TimeoutError:
        logger.info("Tool approval timed out for %s/%s", conversation_id, call_id)
        return False


# ── CRUD Endpoints ──────────────────────────────────────────────────


@router.get("/conversations", response_model=ConversationListResponse)
async def list_conversations(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    svc = _get_svc(db, current_user.id)
    convs = svc.list(current_user.id, limit, offset)
    total = db.query(func.count(Conversation.id)).filter(Conversation.user_id == current_user.id).scalar()
    return ConversationListResponse(
        conversations=[ConversationResponse.model_validate(c) for c in convs],
        total=total,
    )


@router.post("/conversations", response_model=ConversationResponse)
async def create_conversation(
    payload: CreateConversationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    svc = _get_svc(db, current_user.id)
    conv = svc.create(current_user.id, payload.title, payload.repo_id)
    return ConversationResponse.model_validate(conv)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailResponse)
async def get_conversation(
    conversation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    svc = _get_svc(db, current_user.id)
    conv = svc.get(conversation_id, current_user.id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    messages = svc.get_messages(conversation_id, user_id=current_user.id)
    return ConversationDetailResponse(
        id=conv.id,
        title=conv.title,
        repo_id=conv.repo_id,
        model_used=conv.model_used,
        message_count=conv.message_count,
        total_tokens=conv.total_tokens,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=[ConversationMessageResponse.model_validate(m) for m in messages],  # type: ignore[attr-defined]
    )


class RenameConversationPayload(BaseModel):
    title: str


@router.patch("/conversations/{conversation_id}/title", response_model=dict)
async def rename_conversation(
    conversation_id: int,
    payload: RenameConversationPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    svc = _get_svc(db, current_user.id)
    conv = svc.get(conversation_id, current_user.id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if not payload.title or not payload.title.strip():
        raise HTTPException(status_code=400, detail="Title is required")
    svc.update_title(conversation_id, payload.title.strip())
    return {"status": "updated", "title": payload.title.strip()}


@router.delete("/conversations/{conversation_id}", response_model=dict)
async def delete_conversation(
    conversation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    svc = _get_svc(db, current_user.id)
    deleted = svc.delete(conversation_id, current_user.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"status": "deleted"}


def _user_default_model(user_id: int) -> str | None:
    """The chat model this user picked in Settings (empty when unset)."""
    try:
        from backend.app.db.session import SessionLocal
        from backend.app.models.privacy.user_settings import UserModelSettings

        db = SessionLocal()
        try:
            row = (
                db.query(UserModelSettings)
                .filter(UserModelSettings.user_id == user_id)
                .first()
            )
            return (row.default_model if row else None) or None
        finally:
            db.close()
    except Exception:
        return None


# ── Background Generation Task ──────────────────────────────────────
# Runs independently of any HTTP connection. Chunks are pushed into
# a StreamBuffer that any number of SSE consumers can read from.


from backend.app.core.config import settings

_MAX_CHAT_TOOL_ITERATIONS: int = settings.CHAT_MAX_TOOL_ITERATIONS

# Characters of model output held back while streaming so a "TOOL_CALL:"
# directive split across chunk boundaries is still detected. Must exceed
# the longest "TOOL_CALL: <tool_name>" prefix.
# Increased to 256 to handle longer tool names and complex arguments.
_TOOL_CALL_HOLD: int = 256


async def _generate_response_task(
    conversation_id: int,
    user_content: str,
    user_id: int,
    model: str | None = None,
) -> None:
    """Background task: generate LLM response with tool-calling support.

    Runs a loop: LLM call → parse TOOL_CALL → execute tools → repeat.
    Final text response (no TOOL_CALL) is streamed to SSE consumers.
    DB write always happens — even if no consumer is connected.
    """
    try:
        await _generate_response_task_impl(conversation_id, user_content, user_id, model)
    except Exception as e:
        logger.critical(
            "UNHANDLED exception in _generate_response_task conv=%d: %s",
            conversation_id,
            e,
            exc_info=True,
        )
        buffer = stream_manager.get_buffer(conversation_id)
        if buffer and not buffer.done:
            error_msg = f"Generation error: {e}"
            buffer.push(
                f"data: {json.dumps({'type': 'chunk', 'content': error_msg, 'tokens': len(error_msg) // 4})}\n\n"
            )
            buffer.mark_done(error=str(e))


def _build_chat_operational_prompt(user_content: str) -> tuple[str, int]:
    """Build measured tool, routing, and focus instructions for one chat turn."""
    from backend.app.agents.tools.registry import get_tool_registry
    from backend.app.services.intelligence.tool_router import (
        build_tool_choice_hint,
        classify_intent_tools,
    )

    registry = get_tool_registry()
    tool_categories: dict[str, list[str]] = {}
    for tool in registry.get_all():
        category = tool.category or "general"
        tool_categories.setdefault(category, [])
        try:
            properties = tool.schema.get("function", {}).get("parameters", {}).get("properties", {})
            parameter_description = (
                ", ".join(f"{name}: {prop.get('description', name)}" for name, prop in properties.items())
                if properties
                else ""
            )
            approval = " [REQUIRES APPROVAL]" if tool.requires_approval else ""
            tool_categories[category].append(
                f"    - {tool.name}: {tool.description} ({parameter_description}){approval}"
            )
        except Exception:
            tool_categories[category].append(f"    - {tool.name}: {tool.description}")

    sections: list[str] = []
    if tool_categories:
        sections.append(
            "## TOOL USE RULES\n"
            "Call a tool ONLY when you genuinely need to:\n"
            "  - Read a file, search the web, run a command, get system info\n"
            "  - Write/edit files, execute git operations, search memory\n"
            "\n"
            "Do NOT call a tool when:\n"
            "  - The user is just chatting, asking a question, or making a request\n"
            "    that you can answer from what you already know\n"
            "  - The answer is in your training data or can be logically derived\n"
            "  - The user didn't ask for something that requires external action\n"
            "\n"
            "HOW TO CALL:\n"
            "  TOOL_CALL: tool_name(param=value, param2=value2)\n"
            "  Put TOOL_CALL on its own line. Explain what you're doing FIRST, "
            "then call the tool. After results come back, incorporate them.\n"
            "\n"
            "CRITICAL: After a tool returns, RE-READ the user's last message "
            "and answer IT — don't get stuck on intermediate tool outputs.\n"
            "Never call a tool more than once with the same arguments.\n"
        )
        sections.append("Available tools by category:")
        category_order = ["system", "code", "files", "web", "knowledge", "general"]
        ordered_categories = category_order + [
            category for category in tool_categories if category not in category_order
        ]
        for category in ordered_categories:
            if category not in tool_categories:
                continue
            sections.append(f"  [{category.capitalize()}]")
            sections.extend(tool_categories[category])

        intent = classify_intent_tools(user_content)
        intent_hint = build_tool_choice_hint(intent)
        if intent_hint:
            sections.append(intent_hint)

    sections.append(
        "═══════════════════════════════════════════════════\n"
        "CRITICAL: YOU MUST ANSWER THE USER'S LAST MESSAGE\n"
        "═══════════════════════════════════════════════════\n\n"
        "The user's LAST message in this conversation is your ONLY task.\n"
        "- Ignore ALL previous messages except as background context.\n"
        "- If a previous question asked X and now they ask Y: ANSWER Y.\n"
        "- If you just received tool results: USE THEM to answer the question.\n"
        "  Do NOT call another tool unless you genuinely lack information.\n"
        "- If the user changes the subject: FOLLOW THEM. Drop the old topic.\n"
        "- After your last tool call: PRODUCE A FINAL ANSWER. Not another tool call.\n"
        "\n"
        "FAILURE MODE: Calling tools in a loop without answering is a bug.\n"
        "After tool results arrive, your first action should be answering."
    )
    operational_prompt = "\n\n".join(sections)
    from backend.app.agents.token_counter import count_tokens

    return operational_prompt, count_tokens(operational_prompt)


async def _generate_response_task_impl(
    conversation_id: int,
    user_content: str,
    user_id: int,
    model: str | None = None,
) -> None:
    """Implementation of _generate_response_task."""
    import re

    # Ensure tool definitions are imported so @tool decorators fire
    import backend.app.agents.tool_defs  # noqa: F401
    from backend.app.agents.loop import (
        _TOOL_CALL_START_RE,
        _extract_paren_block,
        _parse_tool_calls,
        _strip_tool_calls,
    )
    from backend.app.agents.tools.policy import default_policy
    from backend.app.agents.tools.registry import get_tool_registry
    from backend.app.core.config import settings
    from backend.app.db.session import SessionLocal
    from backend.app.services.intelligence.llm.manager import llm_manager
    from backend.app.services.intelligence.llm.provider import LLMMessage

    registry = get_tool_registry()
    policy = default_policy()
    # Only these names are real directives. Anything else the model writes
    # after "TOOL_CALL:" is prose, not a tool invocation.
    known_tool_names = {t.name for t in registry.get_all()}

    buffer = stream_manager.get_or_create_buffer(conversation_id)
    db = SessionLocal()

    # Set agent workspace so relative paths in write_file etc. resolve
    # to the Cortex project root, not ~/.cortex-agent-workspace
    import os as _os

    if _os.environ.get("AGENT_WORKSPACE") is None:
        if settings.CORTEX_ROOT:
            _os.environ["AGENT_WORKSPACE"] = settings.CORTEX_ROOT
        elif _os.getenv("CORTEX_ROOT"):
            _os.environ["AGENT_WORKSPACE"] = _os.getenv("CORTEX_ROOT")  # type: ignore[assignment]
        else:
            _os.environ["AGENT_WORKSPACE"] = _os.getcwd()

    svc = _get_svc(db, user_id)

    try:
        conv_before = svc.get(conversation_id, user_id)
        is_first_message = conv_before and (conv_before.message_count or 0) == 0
    except Exception:
        is_first_message = False

    # Resolve the model before the message is saved, so the conversation
    # records the model that actually answers.
    # A conversation may name a model; otherwise the user's own default
    # (Settings → Models) is used, and only then the provider's default.
    requested_model = model
    if not requested_model or requested_model.casefold() in {"default", "local"}:
        requested_model = _user_default_model(user_id) or model
    model = await llm_manager.resolve_model_id(requested_model)

    # Save user message (dual-write: DB + filesystem)
    user_tokens = estimate_tokens(user_content)
    user_message_persisted = False
    try:
        svc.add_message(conversation_id, "user", user_content, tokens=user_tokens)
        if model:
            conv = svc.get(conversation_id, user_id)
            if conv:
                conv.model_used = model
        db.commit()
        user_message_persisted = True
    except Exception as exc:
        logger.error("Failed to save user message: %s", exc)
        db.rollback()

    if user_message_persisted:
        # Use the same db session for preference learning to maintain transaction consistency
        try:
            PreferenceLearner(db).learn(
                user_id,
                user_content,
                source="conversation",
                source_id=conversation_id,
            )
        except Exception as exc:
            logger.debug(
                "Inline preference learning failed for user %d: %s",
                user_id,
                exc,
                exc_info=True,
            )
            # Rollback only the preference learning changes, not the main transaction
            try:
                db.rollback()
            except Exception as rollback_exc:
                logger.debug(
                    "Inline preference learning rollback failed for user %d: %s",
                    user_id,
                    rollback_exc,
                    exc_info=True,
                )

    # Build one protocol-owned context prompt. Providers open their own sessions.
    from backend.app.services.interaction.chat_window import ChatWindowBudget
    from backend.app.services.memory.assembly import ContextAssemblyService
    from backend.app.services.memory.protocol import ContextRequest
    from backend.app.services.memory.providers import (
        build_default_providers,
        record_retained_memory_usage,
    )

    conv = svc.get(conversation_id, user_id)
    repo_id = conv.repo_id if conv else None
    operational_prompt, tool_rule_tokens = _build_chat_operational_prompt(user_content)
    resolved_model = model
    model_context_window = await llm_manager.resolve_context_window(resolved_model, db=db)
    output_max_tokens = max(1, settings.LLM_MAX_TOKENS)
    chat_budget = ChatWindowBudget.create(
        context_window=model_context_window,
        requested_max_tokens=output_max_tokens,
        tool_rule_tokens=tool_rule_tokens,
        max_tool_iterations=_MAX_CHAT_TOOL_ITERATIONS,
    )
    base_prompt = settings.CORTEX_SYSTEM_PROMPT.format(name=settings.CORTEX_NAME)

    context_request = ContextRequest(
        session_factory=SessionLocal,
        user_id=user_id,
        user_message=user_content,
        conversation_id=conversation_id,
        repo_id=repo_id,
        model_context_window=model_context_window,
        reserved_output_tokens=chat_budget.reserved_output_tokens,
        tool_overhead_tokens=chat_budget.tool_overhead_tokens,
        base_prompt=base_prompt,
        operational_prompt=operational_prompt,
        purpose="chat",
    )
    assembler = ContextAssemblyService(build_default_providers("chat"))
    assembled = await assembler.build(context_request)
    system_content = assembled.system_prompt

    sources: list[dict] = []
    rag_block = next((block for block in assembled.blocks if block.provider == "rag"), None)
    if rag_block is not None:
        sources = [
            {
                "file_path": item.get("file_path"),
                "score": item.get("score", 0.0),
                "content": str(item.get("text", ""))[:300],
            }
            for item in rag_block.items
        ]

    try:
        record_retained_memory_usage(assembled, SessionLocal, user_id)
    except Exception as exc:
        logger.warning("Memory usage reinforcement failed for user %d: %s", user_id, exc)

    history = svc.get_context_messages(
        conversation_id,
        max_tokens=assembled.remaining_tokens,
        user_id=user_id,
    )

    # Build complete LLM messages from the protocol prompt and newest history.
    llm_messages = [LLMMessage(role="system", content=system_content)]
    for msg in history:  # type: ignore[attr-defined]
        llm_messages.append(LLMMessage(role=msg.role, content=msg.content))
    if not history:
        llm_messages.append(LLMMessage(role="user", content=user_content))
    else:
        last_message = history[-1]
        if last_message.role != "user" or last_message.content != user_content:
            llm_messages.append(LLMMessage(role="user", content=user_content))
    llm_messages = chat_budget.fit_messages(llm_messages)

    full_response = ""
    thinking_content = ""
    response_tokens = 0
    total_tool_calls = 0

    # ── Tool-loop guard: break out of tool-only spiral ─────
    # Tracks consecutive iterations where model emits only tool calls
    # without visible text. After 2+ such iterations, force-break.
    _consecutive_tool_only = 0

    # No native tool detection — always use streaming + text-based TOOL_CALL
    # parsing for ALL iterations. This guarantees per-token delivery every time.

    try:
        for tool_iteration in range(_MAX_CHAT_TOOL_ITERATIONS):
            content = ""
            tool_calls = []
            streamed_visible = ""  # Text already pushed as chunk events

            # Streaming path — runs every iteration for per-token delivery.
            # State machine: _in_tool_call suppresses tool-call text from visible output.
            _in_tool_call = False
            _tool_buf = ""
            # Text held back from the user so a "TOOL_CALL:" directive that
            # straddles a chunk boundary can still be detected. It is flushed
            # as visible text once it is clear no directive starts there.
            _pending = ""
            _think_buf = ""  # Accumulator inside <think> tags
            _in_think = False

            llm_messages = chat_budget.fit_messages(llm_messages)
            async for chunk in llm_manager.chat_stream(
                llm_messages,
                model=model,
                max_tokens=output_max_tokens,
                temperature=0.7,
            ):
                if chunk.get("type") == "thinking":
                    text = chunk.get("text", "")
                    if text:
                        thinking_content += text
                        buffer.push(f"data: {json.dumps({'type': 'thinking', 'content': text})}\n\n")
                    continue

                text = chunk.get("text", "")
                if not text:
                    continue

                # ── Handle <think> tags inline ──────────────────────
                if _in_think:
                    close_idx = text.find("</think>")
                    if close_idx != -1:
                        _think_buf += text[:close_idx]
                        if _think_buf:
                            thinking_content += _think_buf
                            buffer.push(f"data: {json.dumps({'type': 'thinking', 'content': _think_buf})}\n\n")
                        _think_buf = ""
                        _in_think = False
                        text = text[close_idx + 8 :]
                        if not text:
                            continue
                    else:
                        _think_buf += text
                        continue

                think_start = text.find("<think>")
                if think_start != -1:
                    before = text[:think_start]
                    if before:
                        content += before
                        streamed_visible += before
                        buffer.push(f"data: {json.dumps({'type': 'chunk', 'content': before})}\n\n")
                    after_start = text[think_start + 8 :]
                    close_idx = after_start.find("</think>")
                    if close_idx != -1:
                        think_text = after_start[:close_idx]
                        if think_text:
                            thinking_content += think_text
                            buffer.push(f"data: {json.dumps({'type': 'thinking', 'content': think_text})}\n\n")
                        text = after_start[close_idx + 8 :]
                        if not text:
                            continue
                    else:
                        _in_think = True
                        _think_buf = after_start
                        continue

                # ── Tool call detection ────────────────────────────
                if _in_tool_call:
                    # Inside a TOOL_CALL — suppress from visible output
                    _tool_buf += text
                    open_idx = _tool_buf.find("(")
                    if open_idx != -1:
                        result = _extract_paren_block(_tool_buf, open_idx)
                        if result is not None:
                            # Tool call complete — add to content for post-parse
                            content += _tool_buf
                            _in_tool_call = False
                            _tool_buf = ""
                        continue
                    # No "(" so far — a no-arg call ends with its line.
                    nm = _TOOL_CALL_START_RE.match(_tool_buf)
                    if nm:
                        rest = _tool_buf[nm.end() :]
                        nl = rest.find("\n")
                        if nl != -1:
                            content += _tool_buf[: nm.end()]
                            tail = rest[:nl]
                            if tail.strip():
                                content += tail
                                streamed_visible += tail
                                buffer.push(f"data: {json.dumps({'type': 'chunk', 'content': tail})}\n\n")
                            _in_tool_call = False
                            _tool_buf = ""
                            _pending = rest[nl + 1 :]
                    continue

                # Normal mode: look for a TOOL_CALL start in the pending text
                _pending += text
                match = _TOOL_CALL_START_RE.search(_pending)
                if match:
                    tool_name = match.group(1)
                    if tool_name not in known_tool_names:
                        # Not a real tool. It may still be truncated (the name
                        # could continue in the next chunk), so wait for a
                        # delimiter before deciding it is prose.
                        if match.end() >= len(_pending) and re.search(r"\w$", _pending):
                            continue
                        # Prose that merely contains "TOOL_CALL:" — show it.
                        head = _pending[: match.end()]
                        content += head
                        streamed_visible += head
                        buffer.push(f"data: {json.dumps({'type': 'chunk', 'content': head})}\n\n")
                        _pending = _pending[match.end() :]
                        continue

                    # Push text before tool call as visible
                    pre_tool = _pending[: match.start()]
                    if pre_tool:
                        content += pre_tool
                        streamed_visible += pre_tool
                        buffer.push(f"data: {json.dumps({'type': 'chunk', 'content': pre_tool})}\n\n")

                    # Enter tool call mode
                    _tool_buf = _pending[match.start() :]
                    _pending = ""
                    _in_tool_call = True

                    # Check if tool call completes in same buffer
                    open_idx = _tool_buf.find("(")
                    if open_idx != -1:
                        result = _extract_paren_block(_tool_buf, open_idx)
                        if result is not None:
                            content += _tool_buf
                            _in_tool_call = False
                            _tool_buf = ""
                    continue

                # No TOOL_CALL — visible content. Hold back a short tail in
                # case a directive starts across the chunk boundary.
                if len(_pending) > _TOOL_CALL_HOLD:
                    flush = _pending[:-_TOOL_CALL_HOLD]
                    _pending = _pending[-_TOOL_CALL_HOLD:]
                    content += flush
                    streamed_visible += flush
                    buffer.push(f"data: {json.dumps({'type': 'chunk', 'content': flush})}\n\n")

            # ── Post-stream: parse tool calls ────────────────────
            # Flush anything still held back: a directive that never closed
            # (no-arg call) or plain text in the hold-back window.
            if _in_tool_call and _tool_buf:
                content += _tool_buf
                _in_tool_call = False
                _tool_buf = ""
            if _pending:
                content += _pending
                streamed_visible += _pending
                buffer.push(f"data: {json.dumps({'type': 'chunk', 'content': _pending})}\n\n")
                _pending = ""

            content = content.strip()
            tool_calls = _parse_tool_calls(content)
            # Only registered tools are real calls. Anything else the model
            # wrote after "TOOL_CALL:" is prose.
            unknown_tool_calls = [tc for tc in tool_calls if tc["name"] not in known_tool_names]
            tool_calls = [tc for tc in tool_calls if tc["name"] in known_tool_names]
            if unknown_tool_calls:
                logger.info(
                    "Ignored unknown tool directives in conv=%d: %s",
                    conversation_id,
                    [tc["name"] for tc in unknown_tool_calls],
                )

            # Post-stream <think> extraction (models that embed think tags)
            if not thinking_content and "<think>" in content:
                m = re.search(r"<think>(.*?)</think>", content, re.DOTALL)
                if m:
                    thinking_content = m.group(1).strip()
                    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
                    tool_calls = _parse_tool_calls(content)
                    if thinking_content:
                        buffer.push(f"data: {json.dumps({'type': 'thinking', 'content': thinking_content})}\n\n")

            logger.debug(
                "Streaming complete iter=%d: %d chars, %d tool calls",
                tool_iteration,
                len(content),
                len(tool_calls),
            )

            # ── Update visible-text tracking ─────────────────────────
            visible_text = _strip_tool_calls(content).strip()
            if visible_text:
                _consecutive_tool_only = 0
            elif tool_calls:
                _consecutive_tool_only += 1
                logger.info(
                    "Tool-only iteration %d (%d consecutive) for conv=%d",
                    tool_iteration,
                    _consecutive_tool_only,
                    conversation_id,
                )

            if not tool_calls and not content:
                if tool_iteration == 0:
                    content = "I don't have a response for that right now."
                else:
                    # Tool calls fired but model produced no follow-up text.
                    # Surface the tool results we already have rather than going silent.
                    logger.warning(
                        "Empty response after tool calls iter=%d for conv=%d — generating fallback",
                        tool_iteration,
                        conversation_id,
                    )
                    # Collect the last few tool results from llm_messages
                    tool_results = [
                        m.content
                        for m in llm_messages[-3:]
                        if hasattr(m, "content") and "TOOL RESULT" in (m.content or "")
                    ]
                    if tool_results:
                        content = (
                            "Here's what I found:\n\n"
                            + "\n\n".join(tool_results[-2:])
                            + "\n\nLet me know if you need more detail."
                        )
                    else:
                        content = "Done. Let me know what you need next."
                    response_tokens = estimate_tokens(content)
                    buffer.push(
                        f"data: {json.dumps({'type': 'chunk', 'content': content, 'tokens': response_tokens})}\n\n"
                    )

            if tool_calls:
                # If text after tool calls wasn't streamed (suppressed), push it now
                full_visible = _strip_tool_calls(content)
                if full_visible:
                    if full_visible.startswith(streamed_visible):
                        new_text = full_visible[len(streamed_visible) :]
                    else:
                        new_text = full_visible
                    if new_text:
                        buffer.push(f"data: {json.dumps({'type': 'chunk', 'content': new_text})}\n\n")

                for tc in tool_calls:
                    tool_name = tc["name"]
                    tool_args = tc.get("args", {})

                    # Coerce arg types
                    tool_obj = registry.get(tool_name)
                    if tool_obj:
                        from backend.app.agents.loop import _coerce_args

                        tool_args = _coerce_args(tool_args, tool_obj.schema)

                    total_tool_calls += 1

                    # Emit tool_call event
                    buffer.push(f"data: {json.dumps({'type': 'tool_call', 'tool': tool_name, 'args': tool_args})}\n\n")

                    # Check policy
                    decision = policy.evaluate(tool_name, tool_iteration)
                    if decision == "deny":
                        result_text = f"Tool '{tool_name}' was denied by security policy"
                        buffer.push(
                            f"data: {json.dumps({'type': 'tool_result', 'tool': tool_name, 'result': result_text, 'denied': True})}\n\n"
                        )
                        llm_messages.append(
                            chat_budget.tool_result_message(
                                tool_name,
                                result_text,
                                next_step=("Answer the user NOW using this result. Do not call the same tool again."),
                                result_count=len(tool_calls),
                            )
                        )
                        continue

                    if decision == "ask":
                        # Approval required — wait for user decision
                        call_id = f"{conversation_id}_{total_tool_calls}"
                        buffer.push(
                            f"data: {json.dumps({'type': 'tool_approval', 'tool': tool_name, 'args': tool_args, 'call_id': call_id})}\n\n"
                        )

                        # Wait for approval/denial via the approval queue
                        approved = await _wait_for_approval(conversation_id, call_id)

                        if not approved:
                            result_text = f"Tool '{tool_name}' was denied by user"
                            buffer.push(
                                f"data: {json.dumps({'type': 'tool_result', 'tool': tool_name, 'result': result_text, 'denied': True})}\n\n"
                            )
                            llm_messages.append(
                                chat_budget.tool_result_message(
                                    tool_name,
                                    result_text,
                                    next_step=(
                                        "Answer the user NOW using available information. Do not retry the denied tool."
                                    ),
                                    result_count=len(tool_calls),
                                )
                            )
                            continue

                    # Execute the tool
                    try:
                        tool_result = await registry.execute(tool_name, **tool_args)
                    except Exception as exc:
                        tool_result = f"Tool '{tool_name}' execution error: {exc}"

                    # Truncate tool result for SSE stream but keep full result for LLM context
                    # Use a larger limit (2000 chars) and smart truncation with ellipsis
                    TOOL_RESULT_SSE_LIMIT = 2000
                    sse_result = tool_result
                    if len(tool_result) > TOOL_RESULT_SSE_LIMIT:
                        half = TOOL_RESULT_SSE_LIMIT // 2
                        sse_result = tool_result[:half] + "\n...[truncated]...\n" + tool_result[-half:]
                    buffer.push(
                        f"data: {json.dumps({'type': 'tool_result', 'tool': tool_name, 'result': sse_result})}\n\n"
                    )
                    llm_messages.append(
                        chat_budget.tool_result_message(
                            tool_name,
                            tool_result,
                            result_count=len(tool_calls),
                        )
                    )

                # ── Guard: break out of consecutive tool-only spiral ──
                if _consecutive_tool_only >= 2:
                    logger.warning(
                        "Breaking tool-only spiral for conv=%d after %d consecutive tool-only iterations",
                        conversation_id,
                        _consecutive_tool_only,
                    )
                    # Collect tool results from context to synthesize an answer
                    tool_results = [
                        m.content
                        for m in llm_messages[-4:]
                        if hasattr(m, "content") and "TOOL RESULT" in (m.content or "")
                    ]
                    if tool_results:
                        # Extract just the result parts
                        import re as _re

                        result_parts = []
                        for r_text in tool_results[-3:]:
                            extracted = _re.search(
                                r"── TOOL RESULT: \w+ ──\n(.+?)\n── END TOOL RESULT", r_text, _re.DOTALL
                            )
                            if extracted:
                                result_parts.append(extracted.group(1).strip()[:500])
                        if result_parts:
                            full_response = "Here's what I found:\n\n" + "\n\n".join(result_parts)
                        else:
                            full_response = "Done. Let me know if you need more detail."
                    else:
                        full_response = "Done. Let me know what you need next."
                    response_tokens = estimate_tokens(full_response)
                    buffer.push(
                        f"data: {json.dumps({'type': 'chunk', 'content': full_response, 'tokens': response_tokens})}\n\n"
                    )
                    break

                # ── Compact tool results to prevent context overflow ──
                # When llm_messages exceeds 25 entries, prune old TOOL RESULT
                # messages but keep the last 5 and all non-tool messages.
                if len(llm_messages) > 25 and total_tool_calls >= 3:
                    kept: list[LLMMessage] = []
                    tool_result_count = 0
                    for _msg in reversed(llm_messages):
                        content = getattr(_msg, "content", "") or ""
                        if "TOOL RESULT" in content:
                            if tool_result_count >= 5:
                                continue
                            tool_result_count += 1
                        kept.append(_msg)
                    kept.reverse()
                    llm_messages = kept
                    logger.info(
                        "Compacted llm_messages from %d to %d (tool results capped at 5)",
                        len(llm_messages) + (len(kept) - len(llm_messages)),
                        len(kept),
                    )

                # Continue loop — LLM will synthesize tool results
                continue

            # No tool calls — this is the final text response
            full_response = content
            # Strip leading/trailing quotes from model responses
            if len(full_response) >= 2 and full_response.startswith('"') and full_response.endswith('"'):
                full_response = full_response[1:-1]
            response_tokens = estimate_tokens(full_response)

            # Already streamed token-by-token — no final chunk push needed
            break

    except asyncio.CancelledError:
        logger.info("Generation cancelled for conversation %d", conversation_id)
        return
    except RuntimeError as e:
        err_msg = str(e)
        logger.error("Chat generation failed for conv %d: %s", conversation_id, err_msg)
        if "No LLM provider available" in err_msg:
            fallback = "Generation unavailable — no LLM provider. Ensure Ollama is running (try `ollama list` in terminal) and check that LLM_PROVIDER is set correctly."
        else:
            fallback = f"Generation error: {err_msg}"
        full_response = fallback
        response_tokens = estimate_tokens(fallback)
        buffer.push(f"data: {json.dumps({'type': 'chunk', 'content': fallback, 'tokens': response_tokens})}\n\n")
    except Exception as e:
        logger.error("Chat generation error for conversation %s: %s", conversation_id, e)
        error_msg = "An error occurred while generating a response. Please try again."
        full_response = error_msg
        response_tokens = estimate_tokens(error_msg)
        buffer.push(f"data: {json.dumps({'type': 'chunk', 'content': error_msg, 'tokens': response_tokens})}\n\n")
    finally:
        # Ensure the main database session is always closed
        try:
            db.close()
        except Exception:
            pass
        stream_manager.gc()

    # ALWAYS write assistant message to DB
    assistant_persisted = False
    try:
        svc.add_message(
            conversation_id,
            "assistant",
            full_response,
            tokens=response_tokens,
            thinking_content=thinking_content or None,
        )
        db.commit()
        assistant_persisted = True
    except Exception as exc:
        logger.error("Failed to write assistant response to DB: %s", exc)
        db.rollback()

    if is_first_message:
        try:
            title = await svc.generate_title(user_content, model=model)
            svc.update_title(conversation_id, title)
            db.commit()
        except Exception as exc:
            logger.error("Title generation failed: %s", exc)
            db.rollback()

    done_data = {
        "type": "done",
        "total_tokens": response_tokens,
        "sources": sources,
        "tool_calls": total_tool_calls,
    }
    buffer.mark_done(final_data=done_data)

    if assistant_persisted:
        try:
            schedule_conversation_index(conversation_id, user_id)
        except Exception as exc:
            logger.warning(
                "Failed to schedule conversation indexing for conversation %d: %s",
                conversation_id,
                exc,
            )
        try:
            schedule_memory_extraction(conversation_id, user_id, model=model)
        except Exception as exc:
            logger.warning(
                "Failed to schedule memory extraction for conversation %d: %s",
                conversation_id,
                exc,
            )

        stream_manager.gc()


# ── Streaming Chat Endpoints ────────────────────────────────────────


@router.post("/conversations/{conversation_id}/messages", response_model=None)
async def send_message(
    conversation_id: int,
    payload: SendMessageRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Start generating a response. Returns immediately — generation runs in background.

    The frontend should subscribe to GET /conversations/{id}/stream after this.
    """
    logger.debug(
        "send_message called: conv=%s user=%s content_len=%d",
        conversation_id,
        current_user.id,
        len(payload.content),
    )

    # Validate conversation exists and belongs to user
    svc = _get_svc(db, current_user.id)
    conv = svc.get(conversation_id, current_user.id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    # Check if generation is already in progress for this conversation
    existing_buf = stream_manager.get_buffer(conversation_id)
    if existing_buf and not existing_buf.done:
        return {"status": "generating", "conversation_id": conversation_id}

    # Create buffer and start background task
    stream_manager.get_or_create_buffer(conversation_id)
    ctx = copy_request_id_context()
    async def _wrapped() -> Any:
        restore_request_id_context(ctx)
        return await _generate_response_task(
            conversation_id,
            payload.content,
            current_user.id,
            model=payload.model,
        )
    task = asyncio.create_task(_wrapped())
    stream_manager.register_task(conversation_id, task)

    return {"status": "generating", "conversation_id": conversation_id}


@router.get("/conversations/{conversation_id}/stream")
async def stream_conversation(
    conversation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Subscribe to the streaming response for a conversation.

    Can be called before, during, or after generation:
    - Before generation: waits for chunks to appear
    - During generation: receives chunks in real-time
    - After generation: receives buffered chunks, then done event

    Multiple consumers can subscribe simultaneously (multi-tab support).
    """
    # Validate conversation belongs to user
    svc = _get_svc(db, current_user.id)
    conv = svc.get(conversation_id, current_user.id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    buffer = stream_manager.get_buffer(conversation_id)
    if buffer is None:
        # Buffer may not exist yet if subscribed before POST completed
        buffer = await stream_manager.wait_for_buffer(conversation_id, timeout=10.0)

    if buffer is None:
        # No generation happening at all — return done immediately
        async def empty_stream():
            yield f"data: {json.dumps({'type': 'done', 'total_tokens': 0, 'sources': []})}\n\n"

        return StreamingResponse(
            empty_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )

    async def _sse_stream():
        """Read from the StreamBuffer and yield SSE events.

        On connect, yields ALL historical events (catch-up) so resubscribing
        consumers (e.g. after a tab switch) get the full response so far.
        Then continues reading live events from the queue.

        Includes safety timeout: if no data arrives for 5 consecutive reads
        (150s total), emit a done event so the frontend isn't stuck forever.
        """
        try:
            # Catch-up: yield everything this buffer has seen so far
            for event in buffer.get_catch_up():
                yield event
            # If generation already finished, yield done and return
            if buffer.done:
                if buffer.final_data:
                    yield f"data: {json.dumps(buffer.final_data)}\n\n"
                return
            # Live: read new events as they arrive
            empty_streak = 0
            # Use shorter read timeout (10s) with fewer empty reads (3) = 30s total timeout
            SSE_READ_TIMEOUT = 10.0
            SSE_MAX_EMPTY_READS = 3
            while True:
                chunk = await buffer.read(timeout=SSE_READ_TIMEOUT)
                if chunk is None:
                    # Generation complete and buffer drained
                    if buffer.final_data:
                        yield f"data: {json.dumps(buffer.final_data)}\n\n"
                    break
                if chunk:
                    empty_streak = 0
                    yield chunk
                else:
                    empty_streak += 1
                    if empty_streak >= SSE_MAX_EMPTY_READS:
                        logger.warning("SSE stream timeout for conversation %d", conversation_id)
                        if not buffer.done:
                            buffer.mark_done(error="Stream timeout")
                        if buffer.final_data:
                            yield f"data: {json.dumps(buffer.final_data)}\n\n"
                        break
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.error("SSE stream error for conversation %d: %s", conversation_id, exc)

    return StreamingResponse(
        _sse_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@router.post("/conversations/{conversation_id}/cancel", response_model=dict)
async def cancel_generation(
    conversation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Cancel an in-progress generation."""
    svc = _get_svc(db, current_user.id)
    conv = svc.get(conversation_id, current_user.id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    cancelled = stream_manager.cancel_generation(conversation_id)
    return {"status": "cancelled" if cancelled else "not_generating"}


class ToolApprovalPayload(BaseModel):
    call_id: str
    approved: bool


@router.post("/conversations/{conversation_id}/approve", response_model=dict)
async def approve_tool_call(
    conversation_id: int,
    payload: ToolApprovalPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Approve or deny a pending tool call.

    The generation task is awaiting this decision. Once resolved,
    the tool executes (or is skipped) and generation continues.
    """
    svc = _get_svc(db, current_user.id)
    conv = svc.get(conversation_id, current_user.id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    resolved = stream_manager.resolve_approval(conversation_id, payload.call_id, payload.approved)
    if not resolved:
        return {"status": "not_found", "message": "No pending approval with that call_id"}

    return {"status": "resolved", "approved": payload.approved}
