"""Dump the exact system prompt the chat path assembles for one question."""

import asyncio
import sys

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace")

import backend.app.agents  # noqa: F401,E402  (avoid circular import)
from backend.app.api.v1.interaction.conversations import _build_chat_operational_prompt  # noqa: E402
from backend.app.core.config import settings  # noqa: E402
from backend.app.db.session import SessionLocal  # noqa: E402
from backend.app.services.memory.assembly import ContextAssemblyService  # noqa: E402
from backend.app.services.memory.protocol import ContextRequest  # noqa: E402
from backend.app.services.memory.providers import build_default_providers  # noqa: E402

QUESTION = "What is the current date and time? Use the current_datetime tool to find out."


async def main():
    db = SessionLocal()
    operational, tool_tokens = _build_chat_operational_prompt(QUESTION)
    base = settings.CORTEX_SYSTEM_PROMPT.format(name=settings.CORTEX_NAME)
    request = ContextRequest(
        session_factory=SessionLocal,
        user_id=14,
        user_message=QUESTION,
        conversation_id=None,
        repo_id=None,
        model_context_window=8192,
        reserved_output_tokens=1024,
        tool_overhead_tokens=tool_tokens,
        base_prompt=base,
        operational_prompt=operational,
        purpose="chat",
    )
    assembler = ContextAssemblyService(build_default_providers("chat"))
    assembled = await assembler.build(request)
    text = assembled.system_prompt
    print(f"=== FULL SYSTEM PROMPT ({len(text)} chars) ===")
    print(text[:1500])
    print("\n... [middle] ...\n")
    print(text[-2500:])
    db.close()


asyncio.run(main())
