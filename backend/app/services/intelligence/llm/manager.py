from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from dataclasses import dataclass

from backend.app.agents.token_counter import count_message_tokens, count_tokens
from backend.app.core.circuit_breaker import ollama_circuit_breaker
from backend.app.core.config import settings
from backend.app.core.logging import copy_request_id_context, restore_request_id_context
from backend.app.services.intelligence.llm.llama_cpp import LlamaCppProvider
from backend.app.services.intelligence.llm.ollama import OllamaProvider
from backend.app.services.intelligence.llm.provider import LLMMessage, LLMModelInfo, LLMProvider, LLMResponse

logger = logging.getLogger(__name__)

# Circuit breaker for llama.cpp provider
llama_cpp_circuit_breaker = ollama_circuit_breaker.__class__(failure_threshold=3, recovery_timeout=15.0)


@dataclass
class RateLimitConfig:
    """Configuration for rate limiting."""
    requests_per_minute: int = 60
    tokens_per_minute: int = 100000


class TokenBucketRateLimiter:
    """Token bucket rate limiter per user."""

    def __init__(self, config: RateLimitConfig):
        self.config = config
        self._buckets: dict[int, dict] = defaultdict(lambda: {
            "tokens": config.requests_per_minute,
            "last_refill": time.monotonic(),
        })
        self._token_buckets: dict[int, dict] = defaultdict(lambda: {
            "tokens": config.tokens_per_minute,
            "last_refill": time.monotonic(),
        })
        self._lock = asyncio.Lock()

    async def _refill(self, user_id: int, bucket: dict) -> None:
        now = time.monotonic()
        elapsed = now - bucket["last_refill"]
        if elapsed >= 60.0:
            bucket["tokens"] = self.config.requests_per_minute
            bucket["last_refill"] = now

    async def _refill_tokens(self, user_id: int, bucket: dict) -> None:
        now = time.monotonic()
        elapsed = now - bucket["last_refill"]
        if elapsed >= 60.0:
            bucket["tokens"] = self.config.tokens_per_minute
            bucket["last_refill"] = now

    async def consume(self, user_id: int, tokens: int = 1) -> bool:
        """Try to consume tokens for a user. Returns True if allowed, False if rate limited."""
        async with self._lock:
            # Check request rate limit
            req_bucket = self._buckets[user_id]
            await self._refill(user_id, req_bucket)
            if req_bucket["tokens"] < 1:
                return False
            req_bucket["tokens"] -= 1

            # Check token rate limit
            token_bucket = self._token_buckets[user_id]
            await self._refill_tokens(user_id, token_bucket)
            if token_bucket["tokens"] < tokens:
                # Restore request bucket since we can't fulfill
                req_bucket["tokens"] += 1
                return False
            token_bucket["tokens"] -= tokens
            return True

    def get_remaining(self, user_id: int) -> tuple[int, int]:
        """Get remaining requests and tokens for a user."""
        req_bucket = self._buckets.get(user_id, {"tokens": self.config.requests_per_minute})
        token_bucket = self._token_buckets.get(user_id, {"tokens": self.config.tokens_per_minute})
        return (req_bucket["tokens"], token_bucket["tokens"])


# Circuit breaker for llama.cpp provider
llama_cpp_circuit_breaker = ollama_circuit_breaker.__class__(failure_threshold=3, recovery_timeout=15.0)


class LLMManager:
    """Singleton that routes to the best available LLM provider."""

    def __init__(self) -> None:
        self._providers: list[LLMProvider] = []
        self._active: LLMProvider | None = None
        self._semaphore = asyncio.Semaphore(1)  # reset in configure()

        self._total_prompt_tokens: int = 0
        self._total_completion_tokens: int = 0
        self._total_requests: int = 0
        self._total_errors: int = 0

        # Rate limiter per user
        self._rate_limiter = TokenBucketRateLimiter(RateLimitConfig())

        # Periodic health check task
        self._health_check_task: asyncio.Task | None = None
        self._health_check_interval: float = 30.0  # seconds

    def configure(
        self,
        llama_model_path: str | None = None,
        ollama_url: str | None = None,
        n_ctx: int = 16384,
        n_gpu_layers: int = 0,
        n_threads: int = 8,
        n_batch: int = 2048,
        max_tokens: int = 2048,
        temperature: float = 0.7,
        concurrency: int = 4,
        use_mmap: bool = True,
    ) -> None:
        self._providers = []
        self._active = None  # Reset active provider on re-configure
        # Recreate semaphore with configured concurrency
        self._semaphore = asyncio.Semaphore(concurrency)

        # Priority: llama.cpp first (local inference > remote).
        # If a local GGUF model is available, it's faster and uses no network.
        if llama_model_path:
            self._providers.append(
                LlamaCppProvider(
                    model_path=llama_model_path,
                    n_ctx=n_ctx,
                    n_gpu_layers=n_gpu_layers,
                    n_threads=n_threads,
                    n_batch=n_batch,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    concurrency=concurrency,
                    use_mmap=use_mmap,
                )
            )

        if ollama_url:
            self._providers.append(OllamaProvider(base_url=ollama_url))

        # Start periodic health check
        self._start_health_check()

    def _start_health_check(self) -> None:
        """Start the periodic health check background task."""
        if self._health_check_task is not None:
            self._health_check_task.cancel()
        ctx = copy_request_id_context()
        async def _wrapped() -> None:
            restore_request_id_context(ctx)
            await self._periodic_health_check()
        self._health_check_task = asyncio.create_task(_wrapped())

    async def _periodic_health_check(self) -> None:
        """Periodically check all providers and update active if needed."""
        while True:
            try:
                await asyncio.sleep(self._health_check_interval)
                # Check all providers
                for p in self._providers:
                    try:
                        available = await self._check_available(p)
                        if available and self._active != p:
                            # Provider recovered — consider switching if current is unhealthy
                            if self._active is not None:
                                active_available = await self._check_available(self._active)
                                if not active_available:
                                    self._active = p
                                    logger.info(
                                        "Switched active LLM provider to %s (previous unhealthy)",
                                        p.provider_name,
                                    )
                            else:
                                self._active = p
                                logger.info("Set active LLM provider: %s", p.provider_name)
                    except Exception as e:
                        logger.debug("Health check failed for provider %s: %s", p, e)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("Periodic health check failed: %s", e)

    async def stop_health_check(self) -> None:
        """Stop the periodic health check task."""
        if self._health_check_task is not None:
            self._health_check_task.cancel()
            try:
                await self._health_check_task
            except asyncio.CancelledError:
                pass
            self._health_check_task = None

    async def _get_active(self) -> LLMProvider:
        if self._active and await self._check_available(self._active):
            return self._active
        for p in self._providers:
            if await self._check_available(p):
                self._active = p
                logger.info("Active LLM provider: %s", p.provider_name)  # type: ignore[attr-defined]
                return p
        raise RuntimeError("No LLM provider available. Install llama-cpp-python or start Ollama.")

    async def resolve_model_id(self, model: str | None = None) -> str:
        """Resolve aliases to a concrete provider model identifier.

        Raises:
            RuntimeError: If no provider is available or model cannot be resolved.
        """
        if model and model.casefold() not in {"local", "default"}:
            return model
        provider = await self._get_active()
        default_model = await provider.default_model()
        if default_model is None:
            raise RuntimeError("Provider returned no default model")
        return default_model

    async def resolve_context_window(self, model: str | None = None, db=None) -> int:
        """Resolve model context length from the provider, then catalog, then fallback.

        The provider reports the model's live capability. The catalog holds
        family-level defaults scraped from a model library, which can be far
        smaller than the real window (qwen3:8b: 4096 in the catalog vs 40960
        reported by Ollama). A wrong window collapses the chat budget and
        silently drops the whole system prompt.
        """
        provider_window: int | None = None
        try:
            provider = await self._get_active()
            reported = await provider.context_window(model)
            if reported and reported > 0:
                provider_window = int(reported)
        except Exception as exc:
            logger.debug("Provider context lookup failed for %s: %s", model, exc)

        catalog_window = self._catalog_context_window(model, db)
        if provider_window is not None and catalog_window is not None:
            return max(provider_window, catalog_window)
        if provider_window is not None:
            return provider_window
        if catalog_window is not None:
            return catalog_window

        fallback = int(settings.LLM_CONTEXT_SIZE)
        return fallback if fallback > 0 else 8192

    @staticmethod
    def _catalog_context_window(model: str | None, db) -> int | None:
        """Return context metadata for an exact model or exact model family."""
        if db is None or not model:
            return None

        identifiers = [model]
        family = model.split(":", 1)[0]
        if family and family not in identifiers:
            identifiers.append(family)

        try:
            from sqlalchemy import or_

            from backend.app.models.intelligence.model_catalog import ModelCatalog, ProviderModel

            catalog_rows = (
                db.query(ModelCatalog)
                .filter(
                    or_(
                        ModelCatalog.model_id.in_(identifiers),
                        ModelCatalog.family.in_(identifiers),
                    )
                )
                .all()
            )
            for identifier in identifiers:
                for row in catalog_rows:
                    if row.model_id != identifier:
                        continue
                    length = row.context_length_default or row.context_length_max
                    if length and int(length) > 0:
                        return int(length)
            for identifier in identifiers:
                for row in catalog_rows:
                    if row.family != identifier:
                        continue
                    length = row.context_length_default or row.context_length_max
                    if length and int(length) > 0:
                        return int(length)

            provider_rows = (
                db.query(ProviderModel)
                .filter(
                    or_(
                        ProviderModel.provider_model_id.in_(identifiers),
                        ProviderModel.family.in_(identifiers),
                    )
                )
                .all()
            )
            for identifier in identifiers:
                for row in provider_rows:
                    if row.provider_model_id != identifier:
                        continue
                    if row.context_length and int(row.context_length) > 0:
                        return int(row.context_length)
            for identifier in identifiers:
                for row in provider_rows:
                    if row.family != identifier:
                        continue
                    if row.context_length and int(row.context_length) > 0:
                        return int(row.context_length)
        except Exception as exc:
            logger.debug("Model catalog context lookup failed for %s: %s", model, exc)
        return None

    @staticmethod
    def _is_retryable(exc: Exception) -> bool:
        if isinstance(exc, (ConnectionError, TimeoutError)):
            return True
        if isinstance(exc, OSError):
            return True
        if hasattr(exc, "request"):
            return True
        msg = str(exc).lower()
        return any(kw in msg for kw in ("connection", "timeout", "connect", "eof", "reset"))

    async def _check_available(self, provider: LLMProvider) -> bool:
        # Check circuit breaker first
        provider_name = getattr(provider, "provider_name", "unknown")
        logger.info("DEBUG: Checking availability of provider: %s", provider_name)
        if "ollama" in provider_name.lower() and not ollama_circuit_breaker.allow_request():
            logger.debug("Ollama circuit breaker OPEN — skipping availability check")
            return False
        elif "llama" in provider_name.lower() and "cpp" in provider_name.lower() and not llama_cpp_circuit_breaker.allow_request():
            logger.debug("Llama.cpp circuit breaker OPEN — skipping availability check")
            return False

        try:
            if isinstance(provider, OllamaProvider):
                logger.info("DEBUG: Checking Ollama provider availability")
                available = await provider.is_available()
                logger.info("DEBUG: Ollama provider is_available returned: %s", available)
                return available
            elif isinstance(provider, LlamaCppProvider):
                import os

                model_path = getattr(provider, "_model_path", None)
                if not model_path or not os.path.exists(model_path):
                    return False
                # Verify llama-cpp-python is importable
                try:
                    import importlib

                    importlib.import_module("llama_cpp")
                    return True
                except ImportError:
                    logger.warning("llama-cpp-python not installed — llama.cpp unavailable")
                    return False
            return False
        except (ConnectionError, TimeoutError, OSError) as e:
            logger.debug("Provider %s unavailable: %s", getattr(provider, "provider_name", "?"), e)
            return False

    async def chat(
        self,
        messages: list[LLMMessage],
        model: str | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.7,
        db=None,
        user_id: int | None = None,
    ) -> LLMResponse:
        # Rate limiting per user
        if user_id is not None:
            allowed = await self._rate_limiter.consume(user_id, max_tokens)
            if not allowed:
                raise RuntimeError("Rate limit exceeded. Please wait before making more requests.")

        async with self._semaphore:
            provider = await self._get_active()
        provider_name = getattr(provider, "provider_name", "unknown")
        is_ollama = "ollama" in provider_name.lower()
        is_llamacpp = "llama" in provider_name.lower() and "cpp" in provider_name.lower()
        inference_label = "🟢 OLLAMA" if is_ollama else "🔵 LLAMA.CPP" if is_llamacpp else "⚪ UNKNOWN"
        logger.info(
            "═══ INFERENCE [%s] ═══ provider=%s model=%s messages=%d max_tokens=%d",
            inference_label,
            provider_name,
            model or "default",
            len(messages),
            max_tokens,
        )
        max_retries = 3
        last_error = None

        for attempt in range(max_retries + 1):
            try:
                # Check circuit breaker before making the call
                if is_ollama and not ollama_circuit_breaker.allow_request():
                    raise RuntimeError("Ollama circuit breaker OPEN — service unavailable")
                elif is_llamacpp and not llama_cpp_circuit_breaker.allow_request():
                    raise RuntimeError("Llama.cpp circuit breaker OPEN — service unavailable")

                result = await provider.chat_direct(  # type: ignore[attr-defined]
                    messages=messages,
                    model=model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
                self._total_requests += 1
                self._total_prompt_tokens += result.get("tokens_prompt", 0)
                self._total_completion_tokens += result.get("tokens_completion", 0)

                try:
                    if db is None:
                        from backend.app.db.session import SessionLocal

                        db = SessionLocal()
                        close_db = True
                    else:
                        close_db = False
                    try:
                        from backend.app.services.system.usage import UsageTracker

                        tracker = UsageTracker(db)
                        tracker.record_usage(
                            model_name=result.get("model", "unknown"),
                            usage_type="chat",
                            tokens_prompt=result.get("tokens_prompt", 0),
                            tokens_completion=result.get("tokens_completion", 0),
                        )
                    finally:
                        if close_db:
                            db.close()
                except Exception:
                    logger.debug("Failed to record LLM usage tracking", exc_info=True)

                # Record circuit breaker success
                if is_ollama:
                    ollama_circuit_breaker.record_success()
                elif is_llamacpp:
                    llama_cpp_circuit_breaker.record_success()

                return LLMResponse(
                    content=result["content"],
                    model=result.get("model", "unknown"),
                    tokens_prompt=result.get("tokens_prompt", 0),
                    tokens_completion=result.get("tokens_completion", 0),
                    finish_reason=result.get("finish_reason", "stop"),
                )
            except Exception as e:
                last_error = e
                # Record circuit breaker failure
                if is_ollama:
                    ollama_circuit_breaker.record_failure()
                elif is_llamacpp:
                    llama_cpp_circuit_breaker.record_failure()

                if attempt < max_retries and self._is_retryable(e):
                    delay = 2**attempt
                    logger.warning(
                        "LLM chat attempt %d/%d failed: %s. Retrying in %ds...",
                        attempt + 1,
                        max_retries + 1,
                        e,
                        delay,
                    )
                    await asyncio.sleep(delay)
                else:
                    break

        # Record final failure
        if is_ollama:
            ollama_circuit_breaker.record_failure()
        elif is_llamacpp:
            llama_cpp_circuit_breaker.record_failure()

        self._total_errors += 1
        raise RuntimeError(f"LLM chat failed after {max_retries + 1} attempts: {last_error}") from last_error

    async def chat_with_tools(
        self,
        messages: list[LLMMessage],
        tools: list[dict],
        model: str | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.7,
    ) -> dict | None:
        """Native function-calling path. Returns dict with content, tool_calls, tokens.

        Falls back to None if the active provider doesn't support native tools,
        signaling the caller to use text-based TOOL_CALL parsing instead.
        """
        async with self._semaphore:
            provider = await self._get_active()
        provider_name = getattr(provider, "provider_name", "unknown")
        is_ollama = "ollama" in provider_name.lower()
        is_llamacpp = "llama" in provider_name.lower() and "cpp" in provider_name.lower()

        # Check circuit breaker
        if is_ollama and not ollama_circuit_breaker.allow_request():
            raise RuntimeError("Ollama circuit breaker OPEN — service unavailable")
        elif is_llamacpp and not llama_cpp_circuit_breaker.allow_request():
            raise RuntimeError("Llama.cpp circuit breaker OPEN — service unavailable")

        logger.info(
            "═══ INFERENCE TOOL CALL [%s] ═══ provider=%s model=%s message_count=%d",
            "🟢 OLLAMA" if is_ollama else "🔵 LLAMA.CPP",
            provider_name,
            model or "default",
            len(messages),
        )

        if not hasattr(provider, "chat_with_tools"):
            return None

        try:
            result = await provider.chat_with_tools(
                messages=messages,
                tools=tools,
                model=model,
                max_tokens=max_tokens,
                temperature=temperature,
            )
            # Record circuit breaker success
            if is_ollama:
                ollama_circuit_breaker.record_success()
            elif is_llamacpp:
                llama_cpp_circuit_breaker.record_success()

            self._total_requests += 1
            self._total_prompt_tokens += result.get("tokens_prompt", 0)
            self._total_completion_tokens += result.get("tokens_completion", 0)
            return result
        except NotImplementedError:
            return None
        except Exception as e:
            # Record circuit breaker failure
            if is_ollama:
                ollama_circuit_breaker.record_failure()
            elif is_llamacpp:
                llama_cpp_circuit_breaker.record_failure()
            logger.warning("Native tool calling failed, falling back: %s", e)
            return None

    async def chat_stream(
        self,
        messages: list[LLMMessage],
        model: str | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.7,
        db=None,
    ):
        async with self._semaphore:
            provider = await self._get_active()
        provider_name = getattr(provider, "provider_name", "unknown")
        is_ollama = "ollama" in provider_name.lower()
        is_llamacpp = "llama" in provider_name.lower() and "cpp" in provider_name.lower()

        # Check circuit breaker
        if is_ollama and not ollama_circuit_breaker.allow_request():
            raise RuntimeError("Ollama circuit breaker OPEN — service unavailable")
        elif is_llamacpp and not llama_cpp_circuit_breaker.allow_request():
            raise RuntimeError("Llama.cpp circuit breaker OPEN — service unavailable")

        inference_label = "🟢 OLLAMA" if is_ollama else "🔵 LLAMA.CPP" if is_llamacpp else "⚪ UNKNOWN"
        logger.info(
            "═══ INFERENCE STREAM [%s] ═══ provider=%s model=%s messages=%d max_tokens=%d",
            inference_label,
            provider_name,
            model or "default",
            len(messages),
            max_tokens,
        )
        max_retries = 3
        last_error = None

        for attempt in range(max_retries + 1):
            full_response = ""
            try:
                # Check circuit breaker before each attempt
                if is_ollama and not ollama_circuit_breaker.allow_request():
                    raise RuntimeError("Ollama circuit breaker OPEN — service unavailable")
                elif is_llamacpp and not llama_cpp_circuit_breaker.allow_request():
                    raise RuntimeError("Llama.cpp circuit breaker OPEN — service unavailable")

                async for chunk in provider.chat_stream(  # type: ignore[attr-defined]
                    [{"role": m.role, "content": m.content} for m in messages],
                    tools=[],
                    config={"model": model, "max_tokens": max_tokens, "temperature": temperature},
                ):
                    # Providers yield dicts: {"type": "content"|"thinking", "text": "..."}
                    if isinstance(chunk, dict):
                        chunk_type = chunk.get("type", "content")
                        text = chunk.get("text", "")
                        if chunk_type == "content":
                            full_response += text
                        yield chunk
                    else:
                        # Legacy provider yielding plain strings
                        full_response += chunk
                        yield {"type": "content", "text": chunk}

                self._total_requests += 1
                prompt_tokens = count_message_tokens([{"content": m.content} for m in messages])
                completion_tokens = count_tokens(full_response)
                self._total_prompt_tokens += prompt_tokens
                self._total_completion_tokens += completion_tokens

                try:
                    if db is None:
                        from backend.app.db.session import SessionLocal

                        db = SessionLocal()
                        close_db = True
                    else:
                        close_db = False
                    try:
                        from backend.app.services.system.usage import UsageTracker

                        tracker = UsageTracker(db)
                        tracker.record_usage(
                            model_name=model or "unknown",
                            usage_type="chat_stream",
                            tokens_prompt=prompt_tokens,
                            tokens_completion=completion_tokens,
                        )
                    finally:
                        if close_db:
                            db.close()
                except Exception:
                    logger.debug("Failed to record LLM stream usage tracking", exc_info=True)

                # Record circuit breaker success
                if is_ollama:
                    ollama_circuit_breaker.record_success()
                elif is_llamacpp:
                    llama_cpp_circuit_breaker.record_success()

                return
            except Exception as e:
                last_error = e
                # Record circuit breaker failure
                if is_ollama:
                    ollama_circuit_breaker.record_failure()
                elif is_llamacpp:
                    llama_cpp_circuit_breaker.record_failure()

                if attempt < max_retries and self._is_retryable(e):
                    delay = 2**attempt
                    logger.warning(
                        "LLM stream attempt %d/%d failed: %s. Retrying in %ds...",
                        attempt + 1,
                        max_retries + 1,
                        e,
                        delay,
                    )
                    await asyncio.sleep(delay)
                else:
                    break

        # Record final failure
        if is_ollama:
            ollama_circuit_breaker.record_failure()
        elif is_llamacpp:
            llama_cpp_circuit_breaker.record_failure()

        self._total_errors += 1
        raise RuntimeError(f"LLM stream failed after {max_retries + 1} attempts: {last_error}") from last_error

    async def fetch_ollama_catalog(self, force_refresh: bool = False) -> list[LLMModelInfo]:
        """Fetch the Ollama model catalog using the unified three-source pipeline.

        Uses ollama_catalog.OllamaCatalogService which probes:
          1. OCI Registry (registry.ollama.ai) — no auth, no weight download
          2. Cloud API (ollama.com) — /api/tags + /api/show
          3. Local API (localhost:11434) — /api/tags + /api/show
        """
        try:
            from backend.app.services.intelligence.ollama_catalog import get_ollama_catalog

            scraped, _source_status = await get_ollama_catalog(force_refresh=force_refresh)
            if scraped:
                models_data = self._normalize_catalog_models(scraped)
                logger.info("Ollama catalog from unified pipeline: %d models", len(models_data))
                return self._parse_cached_models(models_data)
        except Exception as e:
            logger.warning("Unified catalog fetch failed: %s", e)

        return []

    # ── Catalog helper methods ──────────────────────────────────────

    @staticmethod
    def _parse_cached_models(models_data: list[dict]) -> list[LLMModelInfo]:
        """Parse cached model dicts into LLMModelInfo objects.

        Preserves metadata (variants, hardware_requirements,
        parameter_count) via the dataclass fields on LLMModelInfo.
        """
        results: list[LLMModelInfo] = []
        for m in models_data:
            if not m.get("name"):
                continue
            results.append(
                LLMModelInfo(
                    name=m["name"],
                    size_bytes=m.get("size_bytes", 0),
                    context_length=m.get("context_length", 4096),
                    capabilities=m.get("capabilities", ["chat"]),
                    description=m.get("description", ""),
                    parameter_count=m.get("parameter_count"),
                    variants=m.get("variants", []),
                    hardware_requirements=m.get("hardware_requirements", {"min_ram_gb": 4, "recommended_ram_gb": 8}),
                )
            )
        return results

    @staticmethod
    def _normalize_catalog_models(scraped: list[dict]) -> list[dict]:
        """Normalize catalog output to a standard cache format.

        Groups models by base name (e.g. all ``llama3.1:*`` variants become
        a single entry with a ``variants`` list), so the UI shows one card
        per model family with a variant dropdown.
        """
        families: dict[str, dict] = {}  # base_name -> merged entry
        for model in scraped:
            name = model.get("name", "")
            base = name.split(":")[0]
            size = model.get("size", 0) or model.get("size_bytes", 0)

            if base not in families:
                families[base] = {
                    "name": base,
                    "size_bytes": 0,
                    "context_length": 4096,
                    "capabilities": model.get("capabilities", ["chat"]),
                    "description": model.get("description", ""),
                    "parameter_count": model.get("parameter_size"),
                    "variants": [],
                    "hardware_requirements": {"min_ram_gb": 4, "recommended_ram_gb": 8},
                }

            entry = families[base]
            if name not in entry["variants"]:
                entry["variants"].append(name)
            if size > entry["size_bytes"]:
                entry["size_bytes"] = size
                if model.get("parameter_size"):
                    entry["parameter_count"] = model["parameter_size"]

        return list(families.values())

    @staticmethod
    def _guess_parameter_count(name: str) -> str | None:
        """Try to extract a parameter count string from the model name."""
        import re

        m = re.search(r"(\d+\.?\d*)b", name, re.IGNORECASE)
        if m:
            return f"{m.group(1)}B"
        m = re.search(r"(\d+\.?\d*)m", name, re.IGNORECASE)
        if m:
            return f"{m.group(1)}M"
        return None

    async def refresh_ollama_catalog(self) -> list[LLMModelInfo]:
        """Force refresh the Ollama catalog cache."""
        return await self.fetch_ollama_catalog(force_refresh=True)

    async def list_all_models(self) -> list[LLMModelInfo]:
        all_models: list[LLMModelInfo] = []
        for p in self._providers:
            if await self._check_available(p):
                if hasattr(p, "list_models_async"):
                    all_models.extend(await p.list_models_async())
                else:
                    for m in p.list_models():
                        all_models.append(
                            LLMModelInfo(
                                name=m.get("name", "unknown"),
                                size_bytes=m.get("size_bytes", 0),
                                context_length=m.get("context_length", 4096),
                                capabilities=m.get("capabilities", []),
                                description=m.get("description", ""),
                            )
                        )
        return all_models

    async def health_check(self) -> dict:
        status: dict[str, object] = {}
        for p in self._providers:
            try:
                available = await self._check_available(p)
                status[p.provider_name] = {  # type: ignore[attr-defined]
                    "available": available,
                    "is_active": p is self._active,
                }
            except Exception as e:
                status[p.provider_name] = {  # type: ignore[attr-defined]
                    "available": False,
                    "is_active": False,
                    "error": str(e),
                }
        return status

    def get_metrics(self) -> dict:
        return {
            "total_requests": self._total_requests,
            "total_errors": self._total_errors,
            "total_prompt_tokens": self._total_prompt_tokens,
            "total_completion_tokens": self._total_completion_tokens,
            "active_provider": self._active.provider_name if self._active else None,  # type: ignore[attr-defined]
        }


llm_manager = LLMManager()
