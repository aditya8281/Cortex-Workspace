from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from backend.app.core.config import settings
from backend.app.services.intelligence.llm.provider import LLMModelInfo, LLMProvider

logger = logging.getLogger(__name__)


# Regex to strip Ollama session toggle commands from user messages.
# Matches: /think, /no_think, /nothink (standalone or leading, with optional trailing whitespace/newline)
_THINK_TOGGLE_RE = re.compile(
    r"^\s*/(?:no_think|nothink|think)\s*\n?",
    re.IGNORECASE,
)



def _request_context_length() -> int:
    """Context length to request from Ollama for one call.

    Ollama loads a model with the context it was started with (4096 by
    default). A prompt plus the answer easily exceeds that, and Ollama then
    truncates the prompt without telling anyone — the model loses its
    system prompt (memory, tool rules) and answers short. Asking for the
    window we budget against keeps the two in step.
    """
    configured = int(getattr(settings, "LLM_REQUEST_CONTEXT_LENGTH", 0) or 0)
    if configured > 0:
        return configured
    return int(getattr(settings, "LLM_CONTEXT_SIZE", 0) or 0) or 8192


class OllamaProvider(LLMProvider):
    def __init__(self, base_url: str | None = None):
        url = base_url or settings.OLLAMA_BASE_URL
        self._base_url = url.rstrip("/")
        timeout = getattr(settings, "LLM_TIMEOUT", 120.0)
        self._client = httpx.AsyncClient(base_url=self._base_url, timeout=timeout)
        # model name → does it support thinking? (from Ollama /api/show)
        self._thinking_support: dict[str, bool] = {}

    async def _supports_thinking(self, model: str) -> bool:
        """Ask Ollama whether this model can think. Cached per model.

        The provider used to send ``think: False`` on every request, so
        reasoning models (qwen3, deepseek-r1 …) never produced a thinking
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

    @staticmethod
    def _thinking_requested(messages: list[dict], model_thinks: bool) -> bool:
        """Thinking follows the model's capability, unless the user opts out.

        A leading ``/no_think`` in the last user message turns thinking off
        for that turn; ``/think`` turns it on.
        """
        if not messages:
            return model_thinks
        last = messages[-1]
        content = str(last.get("content", ""))
        if re.match(r"^\s*/(?:no_think|nothink)\b", content, re.IGNORECASE):
            return False
        if re.match(r"^\s*/think\b", content, re.IGNORECASE):
            return True
        return model_thinks

    @staticmethod
    def _strip_toggle_commands(content: str) -> str:
        """Remove Ollama session toggle commands (e.g. /think, /no_think) from a message.

        The toggle itself is honoured by `_thinking_requested`; the command
        itself is removed so it never reaches the model as text.
        """
        return _THINK_TOGGLE_RE.sub("", content).lstrip("\n")

    async def chat(self, messages: list[dict], _tools: list[dict], config: Any) -> tuple[str, list[dict] | None]:
        model = await self._default_model()
        if isinstance(config, dict) and config.get("model"):
            model = config["model"]

        formatted = [{"role": m["role"], "content": self._strip_toggle_commands(m["content"])} for m in messages]
        think = self._thinking_requested(messages, await self._supports_thinking(model))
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
        )
        resp.raise_for_status()
        try:
            data = resp.json()
        except json.JSONDecodeError:
            logger.error("Ollama chat response not valid JSON")
            return "Error: invalid response from Ollama", None
        return data["message"]["content"], None

    async def chat_direct(
        self,
        messages: list,
        model: str | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.7,
    ) -> dict:
        model = model or await self._default_model()
        formatted = [{"role": m.role, "content": self._strip_toggle_commands(m.content)} for m in messages]
        think = self._thinking_requested(
            [{"role": m.role, "content": m.content} for m in messages],
            await self._supports_thinking(model),
        )
        resp = await self._client.post(
            "/api/chat",
            json={
                "model": model,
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
        )
        resp.raise_for_status()
        try:
            data = resp.json()
        except json.JSONDecodeError:
            logger.error("Ollama chat_direct response not valid JSON")
            return {
                "content": "Error: invalid response from Ollama",
                "model": model,
                "tokens_prompt": 0,
                "tokens_completion": 0,
                "finish_reason": "error",
            }
        pt = data.get("prompt_eval_count", 0)
        ct = data.get("eval_count", 0)
        logger.debug(
            "Ollama inference: model=%s, prompt_tokens=%d, completion_tokens=%d",
            model,
            pt,
            ct,
        )
        return {
            "content": data["message"]["content"],
            "model": model,
            "tokens_prompt": pt,
            "tokens_completion": ct,
            "finish_reason": "stop",
        }

    async def chat_with_tools(
        self,
        messages: list,
        tools: list[dict],
        model: str | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.7,
    ) -> dict:
        """Native Ollama tool calling — uses message.tool_calls format.

        Returns:
            {
                "content": str,              # Text response (may be empty if tool call)
                "tool_calls": list[dict] | None,  # [{function: {name, arguments}}]
                "model": str,
                "tokens_prompt": int,
                "tokens_completion": int,
            }
        """
        model = model or await self._default_model()
        formatted = [{"role": m.role, "content": self._strip_toggle_commands(m.content)} for m in messages]

        body: dict[str, Any] = {
            "model": model,
            "messages": formatted,
            "stream": False,
            "think": await self._supports_thinking(model),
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
        }
        if tools:
            body["tools"] = tools

        resp = await self._client.post("/api/chat", json=body)
        resp.raise_for_status()
        try:
            data = resp.json()
        except json.JSONDecodeError:
            logger.error("Ollama chat_with_tools response not valid JSON")
            return {
                "content": "Error: invalid response from Ollama",
                "tool_calls": None,
                "model": model,
                "tokens_prompt": 0,
                "tokens_completion": 0,
            }

        msg = data.get("message", {})
        content = msg.get("content", "")
        raw_tool_calls = msg.get("tool_calls")

        # Normalize tool_calls to standard format
        tool_calls = None
        if raw_tool_calls:
            tool_calls = []
            for tc in raw_tool_calls:
                func = tc.get("function", {})
                tool_calls.append(
                    {
                        "function": {
                            "name": func.get("name", ""),
                            "arguments": func.get("arguments", {}),
                        }
                    }
                )

        pt = data.get("prompt_eval_count", 0)
        ct = data.get("eval_count", 0)
        logger.debug(
            "Ollama chat_with_tools: model=%s, prompt=%d, completion=%d, tool_calls=%s",
            model,
            pt,
            ct,
            bool(tool_calls),
        )
        return {
            "content": content,
            "tool_calls": tool_calls,
            "model": model,
            "tokens_prompt": pt,
            "tokens_completion": ct,
        }

    async def chat_stream(self, messages: list, tools: list, config: Any):
        model = await self._default_model()
        if isinstance(config, dict) and config.get("model"):
            model = config["model"]
        formatted = [{"role": m["role"], "content": self._strip_toggle_commands(m["content"])} for m in messages]
        think = self._thinking_requested(messages, await self._supports_thinking(model))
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

                # ── Path B:<think> tags embedded in "content"
                # (older Ollama or models that inline thinking) ────
                token = msg.get("content", "")
                if not token:
                    continue

                if tag_state == 0:
                    # Look for opening tag — it may arrive mid-token
                    open_idx = token.find("<think>")
                    if open_idx != -1:
                        tag_state = 1
                        before = token[:open_idx]
                        after = token[open_idx + 7 :]
                        if before:
                            yield {"type": "content", "text": before}
                        if after:
                            # Could contain the end tag too — recurse logic
                            end_idx = after.find("</think>")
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
                    end_idx = token.find("</think>")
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
                else:  # tag_state == 2 — normal content after think block
                    yield {"type": "content", "text": token}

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
            except Exception:
                if attempt == 2:
                    logger.warning("Failed to list Ollama models (async) after 3 attempts", exc_info=True)
                    return []
        return []

    async def context_window(self, model: str | None = None) -> int | None:
        """Return the context length Ollama actually serves for *model*.

        The model's metadata advertises its maximum (qwen3:8b: 40960), but the
        server loads it with the context it was started with (OLLAMA_CONTEXT_
        LENGTH, default 4096). Budgeting against the advertised maximum made
        the app build prompts far larger than the server accepts — Ollama then
        truncated them silently, which cut the system prompt (memory, tool
        rules) and left the model answering short.
        """
        model = model or await self._default_model()

        # 1. What the running server has loaded for this model.
        served = await self._served_context_window(model)
        if served:
            return served

        # 2. What the server would load it with.
        configured = settings.OLLAMA_CONTEXT_LENGTH
        if configured and configured > 0:
            return int(configured)

        # 3. The model's advertised maximum.
        try:
            response = await self._client.post("/api/show", json={"model": model})
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            logger.debug("Ollama context lookup failed for %s: %s", model, exc)
            return None

        model_info = payload.get("model_info") or {}
        lengths = [
            int(value)
            for key, value in model_info.items()
            if "context_length" in key.lower() and isinstance(value, (int, float)) and int(value) > 0
        ]
        return max(lengths) if lengths else None

    async def _served_context_window(self, model: str | None) -> int | None:
        """Context length of the model as it is currently loaded in Ollama."""
        try:
            resp = await self._client.get("/api/ps")
            resp.raise_for_status()
            entries = resp.json().get("models") or []
        except Exception:
            return None
        if not model:
            return None

        def _matches(entry_name: str, wanted: str) -> bool:
            base = entry_name.split(":")[0]
            target = wanted.split(":")[0]
            return base == target or entry_name == wanted

        for entry in entries:
            name = entry.get("name") or entry.get("model") or ""
            if _matches(name, model):
                length = entry.get("context_length")
                if isinstance(length, int) and length > 0:
                    return length
        return None

    async def default_model(self) -> str | None:
        """Return the first installed Ollama model as concrete model ID."""
        return await self._default_model()

    async def is_available(self) -> bool:
        for attempt in range(3):
            try:
                resp = await self._client.get("/api/tags")
                return resp.status_code == 200
            except Exception:
                if attempt == 2:
                    return False
        return False

    async def close(self) -> None:
        """Close the underlying httpx client to prevent connection leaks."""
        if hasattr(self, "_client"):
            await self._client.aclose()

    def provider_name(self) -> str:
        return "ollama"

    async def _default_model(self) -> str:
        """Return the default Ollama model for chat.

        An explicitly configured model wins, so installing another model does
        not silently change which one answers.
        """
        models = self.list_models()
        configured = (settings.LLM_DEFAULT_MODEL or "").strip()
        if configured:
            for model in models:
                if model["name"] == configured or model["name"].split(":")[0] == configured.split(":")[0]:
                    return model["name"]
            logger.warning(
                "Configured default model %s is not installed", configured
            )
        if not models:
            return "llama3.2"
        # Prefer models that are NOT embedding-only (i.e., don't have "embedding" capability)
        chat_models = [m for m in models if "embedding" not in m.get("capabilities", [])]
        if chat_models:
            # Further prefer models with reasoning or code capabilities
            reasoning_models = [
                m
                for m in chat_models
                if "reasoning" in m.get("capabilities", []) or "code" in m.get("capabilities", [])
            ]
            if reasoning_models:
                return reasoning_models[0]["name"]
            return chat_models[0]["name"]
        # Fallback: use first model even if embedding-only
        return models[0]["name"]

    def _infer_capabilities(self, name: str) -> list[str]:
        name_lower = name.lower()
        caps = ["chat"]
        if any(x in name_lower for x in ["code", "coder", "starcoder", "deepseek"]):
            caps.append("code")
        if any(x in name_lower for x in ["vision", "llava", "bakllava"]):
            caps.append("vision")
        if any(x in name_lower for x in ["embed", "nomic", "bge"]):
            caps.append("embedding")
        if any(x in name_lower for x in ["reason", "phi", "qwen"]):
            caps.append("reasoning")
        return caps
