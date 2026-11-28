"""
Entrypoint for the FastAPI app — Auth + Memory only.
"""

from __future__ import annotations

import asyncio
import sys
import threading
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

from backend.app.core.logging import copy_request_id_context, restore_request_id_context

# Ensure project root is on sys.path when running this file directly.
_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import Response

from backend.app.api.memory import router as memory_router
from backend.app.api.router import api_router
from backend.app.api.ws import router as ws_router
from backend.app.auth.router import router as auth_router
from backend.app.core.config import settings
from backend.app.core.cors import CORSMiddlewareWithWS as CORSMiddleware
from backend.app.core.csrf import setup_csrf_protection
from backend.app.core.https_redirect import setup_https_redirect
from backend.app.core.logging import get_logger, setup_logging
from backend.app.core.middleware import RequestLoggingMiddleware
from backend.app.core.rate_limit import setup_rate_limiting
from backend.app.core.system_paths import ensure_system_dirs
from backend.app.db.bootstrap import bootstrap_database
from backend.app.services.memory.conversation_index import (
    background_jobs_enabled,
    cancel_conversation_index_tasks,
    run_conversation_index_backfill,
)
from backend.app.services.memory.extraction import cancel_memory_extraction_tasks
from backend.app.services.memory.jobs import (
    cancel_memory_consolidation_tasks,
    start_memory_consolidation_job,
)

setup_logging()

logger = get_logger(__name__)

CONVERSATION_INDEX_INTERVAL_SECONDS = 300
CONVERSATION_INDEX_BATCH_SIZE = 100
_background_tasks: set[asyncio.Task[Any]] = set()


def _background_task_done(task: asyncio.Task[Any]) -> None:
    _background_tasks.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.error(
            "Background task failed: %s",
            error,
            exc_info=(type(error), error, error.__traceback__),
        )


def _start_background_task(coroutine: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
    """Start a background task with request ID context propagation."""
    ctx = copy_request_id_context()
    async def _wrapped() -> Any:
        restore_request_id_context(ctx)
        return await coroutine
    task = asyncio.create_task(_wrapped())
    _background_tasks.add(task)
    task.add_done_callback(_background_task_done)
    return task


async def _cancel_background_tasks() -> None:
    tasks = list(_background_tasks)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _background_tasks.clear()


async def _conversation_index_backfill_loop() -> None:
    while True:
        await run_conversation_index_backfill(limit=CONVERSATION_INDEX_BATCH_SIZE)
        await asyncio.sleep(CONVERSATION_INDEX_INTERVAL_SECONDS)


class RequestSizeLimitMiddleware(BaseHTTPMiddleware):
    """Limit request body size to prevent OOM attacks."""

    # 10MB default, 2MB for upload endpoints
    DEFAULT_LIMIT = 10 * 1024 * 1024  # 10MB
    UPLOAD_PATHS = {"/api/v1/me/profile/photo", "/api/v1/privacy/vault/files/upload"}

    async def dispatch(self, request: Request, call_next):
        # BaseHTTPMiddleware breaks WebSocket upgrades — bypass early
        if request.scope.get("type") == "websocket":
            return await call_next(request)
        if request.method in ("POST", "PUT", "PATCH"):
            content_length = request.headers.get("content-length")
            if content_length:
                try:
                    size = int(content_length)
                except (ValueError, TypeError):
                    return Response(status_code=400, content="Invalid Content-Length header")
                limit = 2 * 1024 * 1024 if request.url.path in self.UPLOAD_PATHS else self.DEFAULT_LIMIT
                if size > limit:
                    return Response(status_code=413, content="Request too large")
        return await call_next(request)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Re-apply logging config after uvicorn has set up its own handlers
    # (uvicorn's dictConfig at startup overwrites any handlers added at import time)
    setup_logging(force=True)

    logger.info("%s started", settings.APP_NAME)

    try:
        ensure_system_dirs()

        if "pytest" not in sys.modules:
            bootstrap_database()

        # Test Redis connectivity (optional — fails open)
        from backend.app.core.redis import redis_cache

        await redis_cache.ping()

        # Test Qdrant connectivity (optional — fails open, circuit breaker handles)
        from backend.app.core.vector_db import get_vector_db

        vdb = get_vector_db()
        if vdb.is_available:
            logger.info("Qdrant connected at %s:%s", settings.QDRANT_HOST, settings.QDRANT_PORT)
        else:
            logger.info(
                "Qdrant not available at %s:%s — vector search will degrade gracefully",
                settings.QDRANT_HOST,
                settings.QDRANT_PORT,
            )

        # Start event bus for cross-domain communication
        from backend.app.core.event_bus import event_bus
        from backend.app.core.event_handlers import on_download_completed  # noqa: F401

        await event_bus.start()
        logger.info("Event bus started")

        # Initialize LLM manager
        from backend.app.services.intelligence.llm.manager import llm_manager

        # Resolve GGUF model path: configured path > auto-downloaded default
        gguf_model_path: str | None = settings.LLM_MODEL_PATH or None
        if not gguf_model_path and settings.LLM_PROVIDER in ("auto", "llama_cpp"):
            try:
                from backend.app.services.download.gguf_downloader import (
                    download_default_gguf,
                    get_default_gguf_path,
                )

                existing = get_default_gguf_path()
                if existing:
                    gguf_model_path = str(existing)
                    logger.info("Using default GGUF model at %s", gguf_model_path)
                else:
                    logger.info("No GGUF model found — downloading default...")
                    downloaded = await download_default_gguf()
                    if downloaded:
                        gguf_model_path = str(downloaded)
                        logger.info("Default GGUF model downloaded to %s", gguf_model_path)
                    else:
                        logger.warning("Default GGUF download failed — falling back to Ollama if available")
            except Exception as e:
                logger.warning("GGUF auto-provisioning failed: %s — falling back", e)

        llm_manager.configure(
            llama_model_path=gguf_model_path,
            ollama_url=settings.OLLAMA_BASE_URL if settings.LLM_PROVIDER in ("auto", "ollama") else None,
            n_ctx=settings.LLM_CONTEXT_SIZE,
            n_gpu_layers=settings.LLM_GPU_LAYERS,
            n_threads=settings.LLM_THREADS,
            n_batch=settings.LLM_BATCH_SIZE,
            max_tokens=settings.LLM_MAX_TOKENS,
            temperature=settings.LLM_TEMPERATURE,
            concurrency=settings.LLM_CONCURRENCY,
            use_mmap=settings.LLM_USE_MMAP,
        )
        llm_status = await llm_manager.health_check()
        logger.info("LLM providers: %s", llm_status)

        try:
            await llm_manager.fetch_ollama_catalog()
            logger.info("Ollama model catalog cached on startup")
        except Exception as e:
            logger.warning("Failed to pre-fetch Ollama catalog on startup: %s", e)

        try:
            from backend.app.db import session as db_session

            if "pytest" not in sys.modules:
                db_session.get_engine()
                logger.info("System database initialized")
        except Exception as e:
            logger.error("Failed to initialize system database on startup: %s", e)

        from backend.app.services.awareness.file_watcher import get_file_watcher_v2

        # The IndexingOrchestrator installs the file-change callback. Without
        # it the watcher only logs events and nothing is ever auto-indexed.
        from backend.app.services.memory.indexing_orchestrator import get_indexing_orchestrator

        get_indexing_orchestrator().start()
        logger.info("File watcher started")

        # Start download manager for model downloads
        from backend.app.services.download.downloader import download_manager

        await download_manager.start()
        logger.info("Download manager started")

        # Start stream manager periodic garbage collection
        from backend.app.services.interaction.stream_manager import _GC_INTERVAL, stream_manager

        await stream_manager.start_gc()
        logger.info("Stream manager GC started (interval=%ss)", _GC_INTERVAL)

        try:
            from backend.app.db.session import SessionLocal as _SyncSession
            from backend.app.models.integration.sync_state import SyncState as _SyncState

            _sdb = _SyncSession()
            try:
                active_states = _sdb.query(_SyncState).filter(_SyncState.status == "active").all()
                _watcher = get_file_watcher_v2()
                for state in active_states:
                    _watcher.watch(state.repo_path)
                if active_states:
                    logger.info("Recovered %d active sync state(s)", len(active_states))
            finally:
                _sdb.close()
        except Exception as e:
            logger.warning("Failed to recover sync states on startup: %s", e)

        # Background library scrape (non-blocking — updates library.json once)
        if "pytest" not in sys.modules:
            try:
                from backend.app.services.intelligence.library_scraper import scrape_library_background

                # Run it on its own thread and event loop. The scrape fetches
                # and regex-parses ~270 pages; on the API loop that starved
                # startup for over two minutes.
                def _run_library_scrape() -> None:
                    try:
                        asyncio.run(scrape_library_background())
                    except Exception as exc:
                        logger.warning("Library scrape failed: %s", exc)

                threading.Thread(target=_run_library_scrape, name="library-scrape", daemon=True).start()
                logger.info("Library scrape started in background")
            except Exception as e:
                logger.warning("Failed to start library scrape: %s", e)

        # Auto-detect Ollama models on startup
        if "pytest" not in sys.modules:
            try:
                from backend.app.db.session import SessionLocal as _SyncSessionLocal
                from backend.app.services.intelligence.ollama_sync import OllamaSyncService

                _sync_db = _SyncSessionLocal()
                try:
                    _sync_result = await OllamaSyncService().sync_installed_models(_sync_db)
                    logger.info(
                        "Ollama model sync: matched=%d created=%d deleted=%d",
                        _sync_result.matched,
                        _sync_result.created,
                        _sync_result.deleted,
                    )
                finally:
                    _sync_db.close()
            except Exception as e:
                logger.warning("Ollama model sync failed on startup: %s", e)

        # Clean up orphaned agent runs left behind by a previous crash/restart
        if "pytest" not in sys.modules:
            from backend.app.db.session import SessionLocal as _SessionLocal
            from backend.app.models.cognition.agent import AgentRun

            db = _SessionLocal()
            try:
                orphaned = db.query(AgentRun).filter(AgentRun.status == "running").count()
                if orphaned > 0:
                    db.query(AgentRun).filter(AgentRun.status == "running").update(
                        {"status": "failed", "error": "Server restarted during execution"}
                    )
                    db.commit()
                    logger.info("Cleaned up %d orphaned agent run(s)", orphaned)
            except Exception as e:
                logger.error("Failed to clean up orphaned agent runs: %s", e)
                db.rollback()
            finally:
                db.close()

        # Periodic Ollama model sync (every 60 seconds)
        if "pytest" not in sys.modules:

            async def _periodic_ollama_sync():
                while True:
                    await asyncio.sleep(60)
                    try:
                        from backend.app.db.session import SessionLocal as _PeriodicSession
                        from backend.app.services.intelligence.ollama_sync import OllamaSyncService

                        _pdb = _PeriodicSession()
                        try:
                            await OllamaSyncService().sync_installed_models(_pdb)
                        finally:
                            _pdb.close()
                    except Exception as e:
                        logger.warning("Periodic Ollama sync failed: %s", e)

            _start_background_task(_periodic_ollama_sync())
            logger.info("Periodic Ollama model sync started (60s interval)")

        if background_jobs_enabled():
            _start_background_task(_conversation_index_backfill_loop())
            logger.info(
                "Conversation indexing backfill started (%ss interval)",
                CONVERSATION_INDEX_INTERVAL_SECONDS,
            )
            start_memory_consolidation_job()

        # Start the arq background worker in-process. Jobs enqueued through
        # enqueue_task() (repo indexing, memory embedding, graph builds) are
        # pushed to a Redis queue and only ever run if a worker consumes it.
        # Without this the queue grows and the UI shows "queued" forever.
        if "pytest" not in sys.modules:
            _arq_worker = None
            _arq_worker_task = None

            async def _start_arq_worker_with_retry(max_retries: int = 5, retry_delay: float = 2.0):
                """Start Arq worker with retry logic for Redis connectivity."""
                for attempt in range(max_retries):
                    try:
                        from arq.worker import Worker

                        from backend.app.tasks.worker import WorkerSettings

                        nonlocal _arq_worker, _arq_worker_task
                        _arq_worker = Worker(
                            functions=list(WorkerSettings.functions),
                            cron_jobs=list(WorkerSettings.cron_jobs),
                            redis_settings=WorkerSettings.redis_settings,
                            keep_result=WorkerSettings.keep_result,
                            keep_result_forever=WorkerSettings.keep_result_forever,
                            on_startup=WorkerSettings.on_startup,
                            on_shutdown=WorkerSettings.on_shutdown,
                        )
                        _arq_worker_task = _start_background_task(_arq_worker.async_run())
                        logger.info("Background task worker started (attempt %d)", attempt + 1)
                        return True
                    except Exception as e:
                        if attempt < max_retries - 1:
                            logger.warning(
                                "Background task worker failed to start (attempt %d/%d): %s. Retrying in %.1fs...",
                                attempt + 1, max_retries, e, retry_delay
                            )
                            await asyncio.sleep(retry_delay)
                        else:
                            logger.error(
                                "Background task worker failed to start after %d attempts: %s. "
                                "Jobs will queue but not execute until Redis is available.",
                                max_retries, e
                            )
                            return False

            # Start worker with retry logic (non-blocking)
            _start_arq_worker_task = _start_background_task(_start_arq_worker_with_retry())

        yield

    except Exception as e:
        # CRITICAL: Catch any lifespan exception that would silently crash uvicorn
        import traceback

        tb = traceback.format_exc()
        logger.critical("LIFESPAN CRASH: %s\n%s", e, tb)
        print(f"\n\nLIFESPAN CRASH: {e}\n{tb}\n", file=sys.stderr)
        sys.stderr.flush()
        raise

    try:
        await _cancel_background_tasks()
    except Exception:
        logger.debug("Background task shutdown skipped", exc_info=True)

    try:
        await cancel_conversation_index_tasks()
    except Exception:
        logger.debug("Conversation indexing task shutdown skipped", exc_info=True)

    try:
        await cancel_memory_extraction_tasks()
    except Exception:
        logger.debug("Memory extraction task shutdown skipped", exc_info=True)

    try:
        await cancel_memory_consolidation_tasks()
    except Exception:
        logger.debug("Memory consolidation task shutdown skipped", exc_info=True)

    # Stop event bus
    try:
        from backend.app.core.event_bus import event_bus

        await event_bus.stop()
        logger.info("Event bus stopped")
    except Exception:
        logger.debug("Event bus stop skipped (test mode)")

    # Stop download manager
    try:
        from backend.app.services.download.downloader import download_manager

        await download_manager.stop()
        logger.info("Download manager stopped")
    except Exception:
        logger.debug("Download manager stop skipped (test mode)")

    # Stop stream manager periodic garbage collection
    try:
        from backend.app.services.interaction.stream_manager import stream_manager

        await stream_manager.stop_gc()
        logger.info("Stream manager GC stopped")
    except Exception:
        logger.debug("Stream manager GC stop skipped (test mode)")

    try:
        from backend.app.services.awareness.file_watcher import get_file_watcher_v2

        get_file_watcher_v2().stop()
        logger.info("File watcher stopped")
    except Exception:
        logger.debug("File watcher stop skipped (test mode)")

    try:
        await redis_cache.close()
    except Exception:
        pass  # event loop may already be closed during test teardown
    logger.info("Redis cache connection closed")


def create_daemon_app() -> FastAPI:
    """Create a FastAPI app configured for daemon operation.

    Used by cortexd CLI. Returns the same app instance as the module-level
    ``app`` for backward compatibility.
    """
    app = FastAPI(
        title=settings.APP_NAME,
        debug=settings.DEBUG,
        version=getattr(settings, "VERSION", "0.1.0"),
        lifespan=lifespan,
    )

    # ⚠️ Middleware stack: order matters. For EVERY BaseHTTPMiddleware subclass
    # that implements its own `dispatch`, you MUST add a WebSocket bypass:
    #     if request.scope.get("type") == "websocket":
    #         return await call_next(request)
    # Without this, ALL WebSocket connections silently break (uvicorn sends
    # a CORS-less 403 instead of the 101 upgrade).
    app.add_middleware(
        CORSMiddleware,  # type: ignore[arg-type]
        allow_origins=settings.ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
    )

    app.add_middleware(RequestLoggingMiddleware)
    app.add_middleware(GZipMiddleware, minimum_size=500)
    app.add_middleware(RequestSizeLimitMiddleware)

    # NOTE: RateLimitMiddleware, CSRFMiddleware, and HTTPSRedirectMiddleware
    # are added inside setup_*() calls below — each HAS the WS bypass check.

    setup_rate_limiting(app)
    setup_csrf_protection(app)
    setup_https_redirect(app)

    app.include_router(
        api_router,
        prefix=settings.API_V1_PREFIX,
    )
    app.include_router(auth_router)
    app.include_router(memory_router)
    app.include_router(ws_router)

    return app


# Module-level app for backward compatibility (existing imports / uvicorn)
app = create_daemon_app()


@app.get("/")
async def root():
    return {"message": f"{settings.APP_NAME} is running 🚀"}
