"""Send the app's assembled prompt straight to Ollama and compare with the app's answer."""

import asyncio
import sys

sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace")
sys.path.insert(0, "/home/adi/Desktop/Cortex-Workspace/testing/e2e")

import backend.app.agents  # noqa: F401,E402
import httpx  # noqa: E402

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
    uid = call("GET", "/auth/me", s).json()["id"]
    cid = call("POST", "/conversations", s, json_body={"title": "direct probe"}).json()["id"]

    operational, tool_tokens = _build_chat_operational_prompt(QUESTION)
    request = ContextRequest(
        session_factory=SessionLocal,
        user_id=uid,
        user_message=QUESTION,
        conversation_id=cid,
        repo_id=None,
        model_context_window=16384,
        reserved_output_tokens=2048,
        tool_overhead_tokens=tool_tokens,
        base_prompt=settings.CORTEX_SYSTEM_PROMPT.format(name=settings.CORTEX_NAME),
        operational_prompt=operational,
        purpose="chat",
    )
    assembled = await ContextAssemblyService(build_default_providers("chat")).build(request)
    system = assembled.system_prompt

    payload = {
        "model": "qwen3:8b",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": QUESTION},
        ],
        "stream": False,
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
    async with httpx.AsyncClient(base_url="http://localhost:11434", timeout=180) as client:
        r = await client.post("/api/chat", json=payload)
        out = r.json().get("message", {}).get("content", "")
    print("=== DIRECT OLLAMA ANSWER ===")
    print(out[:600])
    print("mentions CockroachDB:", "cockroach" in out.lower())
    db.close()


asyncio.run(main())
