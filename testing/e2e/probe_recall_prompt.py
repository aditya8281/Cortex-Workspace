"""Dump the exact system prompt the chat path builds for a conversation."""

import asyncio
import sys

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace")
sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")

import backend.app.agents  # noqa: F401,E402
from client import call, session  # noqa: E402

from backend.app.api.v1.interaction.conversations import _build_chat_operational_prompt  # noqa: E402
from backend.app.core.config import settings  # noqa: E402
from backend.app.db.session import SessionLocal  # noqa: E402
from backend.app.services.memory.assembly import ContextAssemblyService  # noqa: E402
from backend.app.services.memory.protocol import ContextRequest  # noqa: E402
from backend.app.services.memory.providers import build_default_providers  # noqa: E402

QUESTION = "Which database did I choose for the Orion project?"


async def main():
    db = SessionLocal()
    s = session()
    call("GET", "/auth/me", s)
    uid = call("GET", "/auth/me", s).json()["id"]
    r = call("POST", "/conversations", s, json_body={"title": "prompt dump"})
    cid = r.json()["id"]

    operational, tool_tokens = _build_chat_operational_prompt(QUESTION)
    base = settings.CORTEX_SYSTEM_PROMPT.format(name=settings.CORTEX_NAME)
    request = ContextRequest(
        session_factory=SessionLocal,
        user_id=uid,
        user_message=QUESTION,
        conversation_id=cid,
        repo_id=None,
        model_context_window=16384,
        reserved_output_tokens=2048,
        tool_overhead_tokens=tool_tokens,
        base_prompt=base,
        operational_prompt=operational,
        purpose="chat",
    )
    assembler = ContextAssemblyService(build_default_providers("chat"))
    assembled = await assembler.build(request)
    text = assembled.system_prompt
    print(f"=== PROMPT ({len(text)} chars) — blocks: "
          f"{[(b.provider, len(b.text or '')) for b in assembled.blocks]}")
    print(text[:text.find("TOOL USE RULES") if "TOOL USE RULES" in text else 2000])
    db.close()


asyncio.run(main())
