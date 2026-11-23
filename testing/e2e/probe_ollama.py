"""Call Ollama directly with the app's assembled prompt — bypasses all app code."""

import asyncio
import json
import sys

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace")

import backend.app.agents  # noqa: F401,E402
import httpx  # noqa: E402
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
    system = assembled.system_prompt

    payload = {
        "model": "qwen3:8b",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": QUESTION},
        ],
        "stream": True,
        "think": False,
        "options": {
            "num_predict": 512,
            "temperature": 0.7,
            "top_p": 0.9,
            "repeat_penalty": 1.3,
            "repeat_last_n": 256,
            "top_k": 40,
            "mirostat": 2,
            "mirostat_tau": 5.0,
            "mirostat_eta": 0.1,
        },
    }
    content = ""
    async with httpx.AsyncClient(base_url="http://localhost:11434", timeout=180) as client:
        async with client.stream("POST", "/api/chat", json=payload) as r:
            async for line in r.aiter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                content += (chunk.get("message") or {}).get("content") or ""
    msg = {"content": content}
    print("=== RAW OLLAMA REPLY ===")
    print(msg.get("content", "")[:1200])
    print("\ncontains TOOL_CALL:", "TOOL_CALL" in (msg.get("content") or ""))
    print("thinking present:", bool(msg.get("thinking")))
    db.close()


asyncio.run(main())
