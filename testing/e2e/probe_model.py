"""Call the model directly with the app's assembled prompt and show raw output."""

import asyncio
import sys

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace")

import backend.app.agents  # noqa: F401,E402
from backend.app.api.v1.interaction.conversations import _build_chat_operational_prompt  # noqa: E402
from backend.app.core.config import settings  # noqa: E402
from backend.app.db.session import SessionLocal  # noqa: E402
from backend.app.services.intelligence.llm.manager import llm_manager  # noqa: E402
from backend.app.services.intelligence.llm.provider import LLMMessage  # noqa: E402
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
    system = assembled.system_prompt

    model = await llm_manager.resolve_model_id(None)
    print("model:", model)

    for attempt in range(2):
        chunks = []
        async for c in llm_manager.chat_stream(
            [LLMMessage(role="system", content=system), LLMMessage(role="user", content=QUESTION)],
            model=model,
            max_tokens=512,
            temperature=0.7,
        ):
            if c.get("type") == "thinking":
                chunks.append("[THINK]" + (c.get("text") or ""))
            else:
                chunks.append(c.get("text") or "")
        raw = "".join(chunks)
        print(f"\n=== ATTEMPT {attempt + 1} raw output ({len(raw)} chars) ===")
        print(raw[:900])
        print("contains TOOL_CALL:", "TOOL_CALL" in raw)
    db.close()


asyncio.run(main())
