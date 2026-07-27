"""Auto-download a default GGUF model for llama.cpp inference.

Downloads from HuggingFace CDN when no model path is configured.
Stores in ``CortexMemory/models/``.
"""

from __future__ import annotations

import logging
from pathlib import Path

import httpx

from backend.app.core.config import settings

logger = logging.getLogger(__name__)

# Default model: Qwen2.5-1.5B-Instruct Q4_K_M — small, capable, fast on CPU
DEFAULT_GGUF_REPO = "Qwen/Qwen2.5-1.5B-Instruct-GGUF"
DEFAULT_GGUF_FILENAME = "qwen2.5-1.5b-instruct-q4_k_m.gguf"
DEFAULT_GGUF_URL = (
    f"https://huggingface.co/{DEFAULT_GGUF_REPO}/resolve/main/{DEFAULT_GGUF_FILENAME}"
)
# ~1.1 GB — reasonable first download
MIN_EXPECTED_BYTES = 500 * 1024 * 1024  # 500 MB
CHUNK_SIZE = 8 * 1024 * 1024  # 8 MB chunks


def _models_dir() -> Path:
    """Return the canonical models directory."""
    cortex_root = settings.CORTEX_ROOT or "./CortexMemory"
    return Path(cortex_root).expanduser().resolve() / "models"


def get_default_gguf_path() -> Path | None:
    """Return path to the default GGUF model if it exists, else None."""
    path = _models_dir() / DEFAULT_GGUF_FILENAME
    return path if path.is_file() else None


async def download_default_gguf(force: bool = False) -> Path | None:
    """Download the default GGUF model if not already present.

    Returns the path to the model file, or None if download failed.
    If a model is already configured at LLM_MODEL_PATH, returns None (no-op).
    """
    if not force:
        configured = settings.LLM_MODEL_PATH
        if configured and Path(configured).is_file():
            logger.info("GGUF model already configured at %s — skipping auto-download", configured)
            return None

    dest_dir = _models_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / DEFAULT_GGUF_FILENAME

    if dest_path.is_file() and not force:
        logger.info("Default GGUF model exists at %s — skipping download", dest_path)
        return dest_path

    logger.info(
        "Downloading default GGUF model: %s/%s (%.1f GB)",
        DEFAULT_GGUF_REPO,
        DEFAULT_GGUF_FILENAME,
        MIN_EXPECTED_BYTES / (1024**3),
    )

    try:
        async with httpx.AsyncClient(timeout=3600.0, follow_redirects=True) as client, client.stream("GET", DEFAULT_GGUF_URL) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("content-length", 0))
                downloaded = 0
                with open(dest_path, "wb") as f:
                    async for chunk in resp.aiter_bytes(CHUNK_SIZE):
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0 and downloaded % (CHUNK_SIZE * 4) == 0:
                            pct = downloaded / total * 100
                            logger.info(
                                "GGUF download: %.1f/%.1f MB (%d%%)",
                                downloaded / (1024**2),
                                total / (1024**2),
                                int(pct),
                            )

        file_size = dest_path.stat().st_size
        logger.info(
            "GGUF model downloaded: %s (%.1f MB)",
            dest_path,
            file_size / (1024**2),
        )
        return dest_path

    except Exception as e:
        logger.warning("Failed to download default GGUF model: %s", e)
        # Clean up partial download
        if dest_path.exists():
            try:
                dest_path.unlink()
            except OSError:
                pass
        return None


def ensure_llama_cpp_available() -> bool:
    """Check if llama-cpp-python is importable.

    Returns True if available, False otherwise (with a logged message).
    """
    try:
        import llama_cpp  # noqa: F401

        return True
    except ImportError:
        logger.warning(
            "llama-cpp-python not installed. "
            "Run: pip install llama-cpp-python "
            "or: uv sync"
        )
        return False
