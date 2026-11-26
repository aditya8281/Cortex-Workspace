from __future__ import annotations

import asyncio
import logging
import threading
import warnings
from typing import Any

from backend.app.core.circuit_breaker import ollama_circuit_breaker
from backend.app.core.config import settings

logger = logging.getLogger(__name__)

EMBEDDING_DIM = settings.EMBEDDING_DIM


class EmbeddingService:
    """Generate embeddings using ONNX model or Ollama.

    Mock fallback is explicitly disabled — real embeddings are required for
    semantic search quality. Use `embed_with_fallback()` only for testing.
    """

    def __init__(self, model_path: str | None = None):
        self.model_path = model_path or settings.EMBEDDING_MODEL_PATH
        self._model = None
        self._tokenizer = None
        self._load_failed = False
        self._backend: str | None = None  # "onnx" | "ollama" | "mock"
        # Dedicated event loop thread for running async from sync
        self._loop_thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_ready = threading.Event()
        self._tokenizer_lock = threading.Lock()

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        """Get or create the dedicated event loop for async operations."""
        if self._loop is not None and not self._loop.is_closed():
            return self._loop

        def _run_loop(loop: asyncio.AbstractEventLoop):
            asyncio.set_event_loop(loop)
            self._loop_ready.set()
            loop.run_forever()

        self._loop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(target=_run_loop, args=(self._loop,), daemon=True)
        self._loop_thread.start()
        self._loop_ready.wait(timeout=5.0)
        return self._loop

    def _shutdown_loop(self) -> None:
        """Shutdown the dedicated event loop."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._loop_thread is not None:
            self._loop_thread.join(timeout=5.0)
        self._loop = None
        self._loop_thread = None
        self._loop_ready.clear()

    def _load_model(self) -> None:
        if self._backend is not None:
            return

        # Try ONNX first
        model_path = self.model_path
        if model_path:
            try:
                import onnxruntime as ort  # type: ignore[import-not-found]

                self._model = ort.InferenceSession(model_path)
                self._backend = "onnx"
                logger.info("Loaded ONNX model from %s", model_path)
                # Pre-load tokenizer for thread-safety
                self._load_tokenizer()
                # Verify tokenizer works (detect stub tokenizers)
                test_inputs = self._tokenize("test")
                if test_inputs.get("input_ids") == [[0]] and test_inputs.get("attention_mask") == [[1]]:
                    logger.warning("ONNX tokenizer returned stub tensors — falling back")
                    self._backend = None
                    raise RuntimeError("Stub tokenizer detected")
                return
            except ImportError:
                logger.warning("onnxruntime not installed — install with: pip install 'cortex-workspace[embeddings]'")
            except Exception as e:
                logger.warning("Failed to load ONNX model: %s", e)

        # Try Ollama next
        try:
            import httpx  # noqa: F401

            self._backend = "ollama"
            logger.info(
                "Using Ollama embeddings (model=%s, base_url=%s)",
                settings.EMBEDDING_MODEL_NAME,
                settings.OLLAMA_BASE_URL,
            )
            return
        except ImportError:
            logger.warning("httpx not installed — install with: pip install httpx")

        # Mock fallback — last resort
        self._backend = "mock"
        warnings.warn(
            "No embedding backend available (ONNX missing, httpx missing). "
            "Using deterministic mock embeddings — these are NOT semantically meaningful. "
            "Install httpx for Ollama embeddings or cortex-workspace[embeddings] for ONNX.",
            UserWarning,
            stacklevel=2,
        )
        logger.warning("Using mock embeddings (no real backend available)")

    def embed(self, text: str, model: str | None = None) -> list[float]:
        """Embed text using a real backend. Raises on failure — no mock fallback.

        Raises:
            RuntimeError: If no real embedding backend is available or embedding fails.
        """
        self._load_model()
        if self._backend == "onnx" and self._model:
            try:
                inputs = self._tokenize(text)
                result = self._model.run(None, inputs)
                return result[0][0].tolist()
            except Exception as exc:
                raise RuntimeError(f"ONNX embedding failed: {exc}") from exc
        if self._backend == "ollama":
            try:
                return self._run_async(self._embed_via_ollama([text], model=model))[0]
            except Exception as exc:
                raise RuntimeError(f"Ollama embedding failed: {exc}") from exc
        raise RuntimeError("No real embedding backend available")

    def embed_strict(self, text: str, model: str | None = None) -> list[float]:
        """Embed using a real backend; never fall back to deterministic mock vectors.

        This is now an alias for embed() since mock fallback is disabled by default.
        Kept for backward compatibility.
        """
        return self.embed(text, model=model)

    def embed_batch(self, texts: list[str], model: str | None = None) -> list[list[float]]:
        """Embed multiple texts using a real backend. Raises on failure — no mock fallback.

        Raises:
            RuntimeError: If no real embedding backend is available or embedding fails.
        """
        self._load_model()
        if self._backend == "onnx" and self._model:
            try:
                return [self.embed(t) for t in texts]
            except Exception as exc:
                raise RuntimeError(f"ONNX batch embedding failed: {exc}") from exc
        if self._backend == "ollama":
            try:
                return self._run_async(self._embed_via_ollama(texts, model=model))
            except Exception as exc:
                raise RuntimeError(f"Ollama batch embedding failed: {exc}") from exc
        raise RuntimeError("No real embedding backend available")

    def _run_async(self, coro):
        """Run an async coroutine from sync context using dedicated event loop."""
        loop = self._ensure_loop()
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        return future.result()

    async def _embed_via_ollama(self, texts: list[str], model: str | None = None) -> list[list[float]]:
        if not ollama_circuit_breaker.allow_request():
            raise RuntimeError("Ollama circuit breaker is OPEN — service unavailable")

        import httpx

        vectors = []
        try:
            async with httpx.AsyncClient(base_url=settings.OLLAMA_BASE_URL, timeout=30.0) as client:
                for text in texts:
                    vectors.append(await self._embed_one(client, text, model=model))
            ollama_circuit_breaker.record_success()
        except Exception:
            ollama_circuit_breaker.record_failure()
            raise
        return vectors

    async def _embed_one(self, client, text: str, model: str | None = None) -> list[float]:
        """Embed one text via Ollama.

        Modern Ollama exposes POST /api/embed with an "input" field. Older
        builds only provide POST /api/embeddings with "prompt". Try the
        current endpoint first, fall back to the legacy one.
        """
        model = model or settings.EMBEDDING_MODEL_NAME

        resp = await client.post("/api/embed", json={"model": model, "input": text})
        if resp.status_code == 404:
            resp = await client.post("/api/embeddings", json={"model": model, "prompt": text})
        resp.raise_for_status()

        payload = resp.json()
        if "embeddings" in payload:
            embeddings = payload["embeddings"]
            if not embeddings:
                raise RuntimeError(f"Ollama returned no embedding for model '{model}'")
            return embeddings[0]
        if "embedding" in payload:
            return payload["embedding"]
        raise RuntimeError(f"Unexpected Ollama embedding response keys: {sorted(payload)}")

    def _load_tokenizer(self) -> None:
        """Load the tokenizer for ONNX model. Thread-safe."""
        with self._tokenizer_lock:
            if self._tokenizer is not None:
                return
            try:
                from transformers import AutoTokenizer  # type: ignore

                self._tokenizer = AutoTokenizer.from_pretrained("nomic-ai/nomic-embed-text-v1", trust_remote_code=True)
            except ImportError:
                raise RuntimeError("transformers not installed. Install with: pip install transformers")
            except Exception as e:
                raise RuntimeError(f"Failed to load tokenizer: {e}")

    def _tokenize(self, text: str) -> dict[str, Any]:
        """Tokenize text for ONNX model. Raises RuntimeError if tokenizer not loaded."""
        # Ensure tokenizer is loaded (thread-safe)
        self._load_tokenizer()
        if self._tokenizer is None:
            raise RuntimeError("Tokenizer not loaded")
        encoded = self._tokenizer(text, return_tensors="np", padding=True, truncation=True, max_length=512)
        return {k: v.tolist() for k, v in encoded.items()}

    def _mock_embed(self, text: str) -> list[float]:
        import hashlib

        h = hashlib.md5(text.encode()).digest()
        vec = [b / 255.0 for b in h]
        vec = vec * (EMBEDDING_DIM // len(vec)) + vec[: EMBEDDING_DIM % len(vec)]
        norm = sum(v * v for v in vec) ** 0.5
        return [v / norm for v in vec]

    def embed_single(self, text: str, model: str | None = None) -> list[float]:
        """Embed a single text into a vector (alias for embed)."""
        return self.embed(text, model=model)

    def embed_with_fallback(self, text: str, model: str | None = None) -> list[float]:
        """Embed with mock fallback — FOR TESTING ONLY.

        This method provides the old behavior of falling back to deterministic
        mock embeddings when real backends fail. Do not use in production code.
        """
        self._load_model()
        if self._backend == "onnx" and self._model:
            try:
                inputs = self._tokenize(text)
                result = self._model.run(None, inputs)
                return result[0][0].tolist()
            except Exception as e:
                logger.warning("ONNX embedding failed: %s, falling back to mock", e)
                return self._mock_embed(text)
        if self._backend == "ollama":
            try:
                return self._run_async(self._embed_via_ollama([text], model=model))[0]
            except Exception as e:
                logger.warning("Ollama embedding failed: %s, falling back to mock", e)
                return self._mock_embed(text)
        return self._mock_embed(text)

    def embed_batch_with_fallback(self, texts: list[str], model: str | None = None) -> list[list[float]]:
        """Embed batch with mock fallback — FOR TESTING ONLY."""
        self._load_model()
        if self._backend == "onnx" and self._model:
            try:
                return [self.embed_with_fallback(t) for t in texts]
            except Exception as e:
                logger.warning("ONNX batch embedding failed: %s, falling back to mock", e)
                return [self._mock_embed(t) for t in texts]
        if self._backend == "ollama":
            try:
                return self._run_async(self._embed_via_ollama(texts, model=model))
            except Exception as e:
                logger.warning("Ollama batch embedding failed: %s, falling back to mock", e)
                return [self._mock_embed(t) for t in texts]
        return [self._mock_embed(t) for t in texts]

    def _get_model_name(self, model: str | None = None) -> str:
        if self._backend == "onnx":
            return "onnx-nomic-embed-text"
        elif self._backend == "ollama":
            return model or settings.EMBEDDING_MODEL_NAME
        return "mock-embedding"

    def compute_embedding_id(self, text: str, file_path: str | None = None, chunk_index: int | None = None) -> str:
        """Compute a deterministic embedding ID for deduplication.

        Includes file_path and chunk_index to prevent collisions
        when the same content appears in different files/chunks.
        """
        import hashlib

        # Include file_path and chunk_index to prevent cross-file collisions
        parts = [text]
        if file_path:
            parts.append(file_path)
        if chunk_index is not None:
            parts.append(str(chunk_index))
        combined = "\x00".join(parts)
        return hashlib.sha256(combined.encode()).hexdigest()[:32]


_embedding_service: EmbeddingService | None = None
_embedding_service_lock = threading.Lock()


def get_embedding_service() -> EmbeddingService:
    """Get or create the global EmbeddingService singleton (thread-safe)."""
    global _embedding_service
    if _embedding_service is None:
        with _embedding_service_lock:
            if _embedding_service is None:
                _embedding_service = EmbeddingService()
    return _embedding_service


def resolve_user_embedding_model(db, user_id: int | None) -> str | None:
    """Return the embedding model the user picked in Settings, if any."""
    if user_id is None:
        return None
    try:
        from backend.app.models.privacy.user_settings import UserModelSettings

        row = db.query(UserModelSettings).filter(UserModelSettings.user_id == user_id).first()
        return row.embedding_model if row else None
    except Exception:
        return None
