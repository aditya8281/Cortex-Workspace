from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import httpx

from backend.app.core.config import settings
from backend.app.services.intelligence.llm.provider import LLMMessage, LLMModelInfo, LLMProvider, LLMResponse

logger = logging.getLogger(__name__)

# Max context length we request from Ollama (can be overridden by config)
_MAX_CONTEXT_LENGTH = 128000

# Used to request a specific context length from Ollama
def _request_context_length() -> int:
    return _MAX_CONTEXT_LENGTH


class OllamaProvider(LLMProvider):
    """Ollama LLM provider with native tool calling support."""

    def __init__(self, base_url: str | None = None):
        self._base_url = base_url or settings.OLLAMA_BASE_URL
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(120.0, connect=10.0),
        )
        # model name -> does it support thinking? (from Ollama /api/show)
        self._thinking_support: dict[str, bool] = {}

    async def _default_model(self) -> str:
        """Get the default model from settings or first available."""
        try:
            models = await self.list_models_async()
            if models:
                return models[0].name
        except Exception:
            pass
        return "qwen3:8b"

    async def _supports_thinking(self, model: str) -> bool:
        """Ask Ollama whether this model can think. Cached per model.

        The provider used to send ``think: False`` on every request, so
        reasoning models (qwen3, deepseek-r1 ...) never produced a thinking
        block no matter what the UI offered.
        """
        cached = self._thinking_support.get(model)
        if cached is not None:
            return cached
        supported = False
        try:
            resp = await self._client.post("/api/show", json={"model": model})
            resp.raise_for_status()
            capabilities = resp.json().get("capabilities") or []
            supported = "thinking" in capabilities
        except Exception as exc:
            logger.debug("Could not read capabilities for %s: %s", model, exc)
        self._thinking_support[model] = supported
        return supported

    def provider_name(self) -> str:
        return "ollama"

    async def is_available(self) -> bool:
        """Check if Ollama service is available."""
        try:
            resp = await self._client.get("/api/tags", timeout=5.0)
            return resp.status_code == 200
        except Exception:
            return False

    @staticmethod
    def _thinking_requested(messages: list, model_thinks: bool) -> bool:
        """Thinking follows the model's capability, unless the user opts out.

        A leading ``/no_think`` in the last user message turns thinking off
        for that turn; ``/think`` turns it on.
        """
        if not messages:
            return model_thinks
        last = messages[-1]
        content = str(last.get("content", "")).strip()
        # Check for explicit toggle at the start of the message
        if content.lower().startswith("/think"):
            return True
        if content.lower().startswith("/no_think"):
            return False
        return model_thinks

    async def chat(self, messages: list[dict], tools: list[dict], config: Any) -> tuple[str, list[dict] | None]:
        """Standard chat — falls back to text-based TOOL_CALL for tool calls."""
        model = await self._default_model()
        formatted = [{"role": m["role"], "content": m["content"]} for m in messages]
        think = self._thinking_requested(messages, await self._supports_thinking(model))

        for attempt in range(3):
            try:
                resp = await self._client.post(
                    "/api/chat",
                    json={
                        "model": model,
                        "messages": formatted,
                        "stream": False,
                        "think": think,
                        "options": {
                            "num_ctx": _request_context_length(),
                            "num_predict": (config or {}).get("max_tokens", 2048),
                            "temperature": (config or {}).get("temperature", 0.7),
                            "top_p": 0.9,
                            "repeat_penalty": 1.3,
                            "repeat_last_n": 256,
                            "top_k": 40,
                            "mirostat": 2,
                            "mirostat_tau": 5.0,
                            "mirostat_eta": 0.1,
                        },
                    },
                    timeout=120.0,
                )
                resp.raise_for_status()
                data = resp.json()
                content = data.get("message", {}).get("content", "")
                tool_calls = data.get("message", {}).get("tool_calls")
                return content, tool_calls
            except Exception as e:
                if attempt == 2:
                    logger.error("Ollama chat failed after 3 attempts: %s", e)
                    raise
                await asyncio.sleep(2 ** attempt)
        # All attempts failed
        raise RuntimeError("Ollama chat failed after 3 attempts")

    async def chat_direct(
        self,
        messages: list[LLMMessage],
        model: str | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.7,
    ) -> LLMResponse:
        """Direct chat without tools, returns structured response."""
        resolved_model = model or await self._default_model()
        formatted = [{"role": m.role, "content": m.content} for m in messages]
        think = self._thinking_requested(
            [{"role": m.role, "content": m.content} for m in messages],
            await self._supports_thinking(resolved_model),
        )

        for attempt in range(3):
            try:
                resp = await self._client.post(
                    "/api/chat",
                    json={
                        "model": resolved_model,
                        "messages": formatted,
                        "stream": False,
                        "think": think,
                        "options": {
                            "num_ctx": _request_context_length(),
                            "num_predict": max_tokens,
                            "temperature": temperature,
                            "top_p": 0.9,
                            "repeat_penalty": 1.3,
                            "repeat_last_n": 256,
                            "top_k": 40,
                            "mirostat": 2,
                            "mirostat_tau": 5.0,
                            "mirostat_eta": 0.1,
                        },
                    },
                    timeout=120.0,
                )
                resp.raise_for_status()
                data = resp.json()
                content = data.get("message", {}).get("content", "")
                tokens_prompt = data.get("prompt_eval_count", 0)
                tokens_completion = data.get("eval_count", 0)

                return LLMResponse(
                    content=content,
                    model=resolved_model,
                    tokens_prompt=tokens_prompt,
                    tokens_completion=tokens_completion,
                    finish_reason="stop",
                )
            except Exception as e:
                if attempt == 2:
                    logger.error("Ollama chat_direct failed after 3 attempts: %s", e)
                    raise
                await asyncio.sleep(2 ** attempt)
        # All attempts failed
        raise RuntimeError("Ollama chat_direct failed after 3 attempts")

    async def chat_stream(self, messages: list, tools: list, config: Any):
        model = await self._default_model()
        if isinstance(config, dict) and config.get("model"):
            model = config["model"]
        formatted = [{"role": m["role"], "content": m["content"]} for m in messages]
        think = self._thinking_requested(messages, await self._supports_thinking(model))
        # Use try/finally to ensure response is always closed, even on mid-stream exceptions
        # The async with handles cleanup, but this is an extra safety net
        async with self._client.stream(
            "POST",
            "/api/chat",
            json={
                "model": model,
                "messages": formatted,
                "stream": True,
                "think": think,
                "options": {
                    "num_ctx": _request_context_length(),
                    "num_predict": (config or {}).get("max_tokens", 2048),
                    "temperature": (config or {}).get("temperature", 0.7),
                    "top_p": 0.9,
                    "repeat_penalty": 1.3,
                    "repeat_last_n": 256,
                    "top_k": 40,
                    "mirostat": 2,
                    "mirostat_tau": 5.0,
                    "mirostat_eta": 0.1,
                },
            },
        ) as resp:
            resp.raise_for_status()
            # State: 0=normal, 1=in-tag-think-block, 2=post-tag-think
            tag_state = 0
            # Dedup tracking for Ollama's thinking field — some versions
            # send cumulative thinking text, some send incremental.
            # Accumulate what we've emitted and only yield the new suffix.
            _thinking_acc = ""
            async for line in resp.aiter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning("Ollama streaming: non-JSON line (%.80s)", line)
                    continue
                if "message" not in chunk:
                    continue
                msg = chunk["message"]

                # ── Path A: separate "thinking" field (Ollama 0.6+ with
                # Qwen3 / DeepSeek R1 / etc.) ────────────────────────
                thinking_field = msg.get("thinking", "")
                # Dedup: cumulative streams repeat the whole text so far,
                # incremental streams only send the new chunk. Detect which
                # by checking whether this chunk extends what we have seen.
                if thinking_field:
                    if len(thinking_field) > len(_thinking_acc) and thinking_field.startswith(_thinking_acc):
                        delta = thinking_field[len(_thinking_acc) :]
                        _thinking_acc = thinking_field
                    elif _thinking_acc.startswith(thinking_field):
                        delta = ""  # duplicate or partial repeat
                    else:
                        delta = thinking_field
                        _thinking_acc += thinking_field
                    if delta:
                        yield {"type": "thinking", "text": delta}

                    # ── Path B: ❓ tags embedded in "content"
                    # (older Ollama or models that inline thinking) ────
                    token = msg.get("content", "")
                    if not token:
                        continue

                    if tag_state == 0:
                        # Look for opening tag — it may arrive mid-token
                        open_idx = token.find("❓")
                        if open_idx != -1:
                            tag_state = 1
                            before = token[:open_idx]
                            after = token[open_idx + 7 :]
                            if before:
                                yield {"type": "content", "text": before}
                            if after:
                                # Could contain the end tag too — recurse logic
                                end_idx = after.find("❓")
                                if end_idx != -1:
                                    yield {"type": "thinking", "text": after[:end_idx]}
                                    tag_state = 2
                                    rest = after[end_idx + 8 :]
                                    if rest:
                                        yield {"type": "content", "text": rest}
                                else:
                                    yield {"type": "thinking", "text": after}
                            continue
                        yield {"type": "content", "text": token}
                    elif tag_state == 1:
                        end_idx = token.find("❓")
                        if end_idx != -1:
                            before = token[:end_idx]
                            after = token[end_idx + 8 :]
                            if before:
                                yield {"type": "thinking", "text": before}
                            tag_state = 2
                            if after:
                                yield {"type": "content", "text": after}
                        else:
                            yield {"type": "thinking", "text": token}
                            continue
                        yield {"type": "content", "text": token}
                    else:  # tag_state == 2 — normal content after think block
                        yield {"type": "content", "text": token}

            # Ensure response body is fully consumed to release connection
            # This is a safety net in case the async generator exits early
            await resp.aclose()

    def list_models(self) -> list[dict[str, Any]]:
        for attempt in range(3):
            try:
                resp = httpx.get(f"{self._base_url}/api/tags", timeout=5.0)
                resp.raise_for_status()
                data = resp.json()
                models = []
                for m in data.get("models", []):
                    name = m["name"]
                    quantization = self._parse_quantization(name)
                    models.append(
                        {
                            "name": name,
                            "size_bytes": m.get("size", 0),
                            "quantization": quantization,
                            "context_length": 4096,
                            "capabilities": self._infer_capabilities(name),
                            "description": f"Ollama model: {name}",
                        }
                    )
                return models
            except Exception:
                if attempt == 2:
                    logger.warning("Failed to list Ollama models after 3 attempts", exc_info=True)
                    return []
        return []

    def _parse_quantization(self, name: str) -> str | None:
        """Parse quantization from Ollama model tag."""
        name_lower = name.lower()
        for q in ["q4_k_m", "q5_k_m", "q8_0", "q4_k_s", "q5_k_s", "q6_k", "f16", "f32", "q4_0", "q3_k_m", "iq4_xs"]:
            if q in name_lower:
                return q.upper()
        return None

    async def list_models_async(self) -> list[LLMModelInfo]:
        for attempt in range(3):
            try:
                resp = await self._client.get("/api/tags")
                resp.raise_for_status()
                data = resp.json()
                models = []
                for m in data.get("models", []):
                    name = m["name"]
                    quantization = self._parse_quantization(name)
                    models.append(
                        LLMModelInfo(
                            name=name,
                            size_bytes=m.get("size", 0),
                            quantization=quantization,
                            context_length=4096,
                            capabilities=self._infer_capabilities(name),
                            description=f"Ollama model: {name}",
                        )
                    )
                return models
            except Exception as e:
                if attempt == 2:
                    logger.warning("Unified catalog fetch failed: %s", e)
                    return []
        return []

    def _parse_cached_models(self, models_data: list[dict]) -> list[LLMModelInfo]:
        """Parse cached model dicts into LLMModelInfo objects."""
        results: list[LLMModelInfo] = []
        for m in models_data:
            if not m.get("name"):
                continue
            results.append(
                LLMModelInfo(
                    name=m["name"],
                    size_bytes=m.get("size", 0),
                    quantization=self._parse_quantization(m["name"]),
                    context_length=m.get("context_length", 4096),
                    capabilities=self._infer_capabilities(m["name"]),
                    description=f"Ollama model: {m['name']}",
                )
            )
        return results

    def _infer_capabilities(self, name: str) -> list[str]:
        """Infer model capabilities from name."""
        caps = []
        name_lower = name.lower()
        if "code" in name_lower:
            caps.append("code")
        if "vision" in name_lower or "llava" in name_lower:
            caps.append("vision")
        if "embed" in name_lower:
            caps.append("embedding")
        if "qwen" in name_lower:
            caps.append("thinking")
        if "deepseek" in name_lower and "r1" in name_lower:
            caps.append("reasoning")
        return caps
