"""Indexing orchestrator — routes file changes to the correct indexer."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from sqlalchemy.orm import Session

from backend.app.services.awareness.file_watcher import FileChange, FileWatcherV2, get_file_watcher_v2
from backend.app.services.memory.document_indexer import DocumentIndexer

logger = logging.getLogger(__name__)

CODE_EXTENSIONS = {
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".rs",
    ".go",
    ".java",
    ".c",
    ".cpp",
    ".h",
    ".rb",
    ".php",
    ".swift",
    ".kt",
    ".sql",
    ".sh",
}

DOCUMENT_EXTENSIONS = {
    ".md",
    ".markdown",
    ".rst",
    ".txt",
    ".log",
    ".ipynb",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".xml",
    ".html",
    ".css",
}


class IndexingOrchestrator:
    """Routes file changes to the appropriate indexer.

    File-change callbacks fire on a watchdog thread, long after the request
    that registered the watch finished. Holding on to a request-scoped
    ``Session`` therefore meant every later event hit a detached/closed
    session (``DetachedInstanceError``). The orchestrator opens its own
    session per event through ``session_factory`` instead.
    """

    def __init__(
        self,
        db: Session | None = None,
        document_indexer: DocumentIndexer | None = None,
        file_watcher: FileWatcherV2 | None = None,
        session_factory: Callable[[], Session] | None = None,
    ):
        self._session_factory = session_factory
        self._db = db
        self._doc_indexer = document_indexer
        self._watcher = file_watcher or get_file_watcher_v2()
        self._watcher.set_callback(self._handle_change)

    def start_watching(self, repo_path: str) -> bool:
        return self._watcher.watch(repo_path)

    def stop_watching(self, repo_path: str) -> bool:
        return self._watcher.unwatch(repo_path)

    def start(self) -> None:
        self._watcher.start()

    def stop(self) -> None:
        self._watcher.stop()

    def _handle_change(self, change: FileChange) -> None:
        ext = Path(change.path).suffix.lower()

        if ext in CODE_EXTENSIONS:
            logger.debug("Code change (deferred to existing pipeline): %s", change.path)
            return

        if ext not in DOCUMENT_EXTENSIONS:
            return

        session: Session | None = None
        indexer = self._doc_indexer
        try:
            if indexer is None:
                if self._session_factory is None:
                    logger.debug("No session factory configured — skipping %s", change.path)
                    return
                session = self._session_factory()
                indexer = DocumentIndexer(session)

            user_id = self._resolve_user_id(session, change.path)

            if change.event_type == "deleted":
                indexer.remove_file(change.path)
            elif change.event_type in ("created", "modified", "moved"):
                indexer.index_file(change.path, user_id=user_id)
        except Exception:
            logger.exception("Failed to handle file change: %s", change.path)
            if session is not None:
                try:
                    session.rollback()
                except Exception:
                    logger.debug("Rollback failed for %s", change.path, exc_info=True)
        finally:
            if session is not None:
                try:
                    session.close()
                except Exception:
                    logger.debug("Session close failed for %s", change.path, exc_info=True)

    @staticmethod
    def _resolve_user_id(session: Session | None, file_path: str) -> int | None:
        """Find the owner of the repository a changed file belongs to."""
        if session is None:
            return None
        try:
            from backend.app.models.awareness.repo_index import RepoIndex

            best: RepoIndex | None = None
            for repo in session.query(RepoIndex).all():
                root = (repo.repo_path or "").rstrip("/")
                if not root:
                    continue
                if (file_path == root or file_path.startswith(f"{root}/")) and (
                    best is None or len(root) > len((best.repo_path or "").rstrip("/"))
                ):
                    best = repo
            return best.user_id if best is not None else None
        except Exception:
            logger.debug("Could not resolve repo owner for %s", file_path, exc_info=True)
            return None


_orchestrator: IndexingOrchestrator | None = None
_orchestrator_lock = threading.Lock()


def get_indexing_orchestrator(db: Session | None = None) -> IndexingOrchestrator:
    """Return the process-wide indexing orchestrator.

    ``db`` is accepted for call-site compatibility but deliberately not
    retained: a global singleton that captured the first request's session
    used it for every later file event (P0-32). The orchestrator works from
    a session factory instead, so each event gets a fresh session.
    """
    global _orchestrator
    del db
    if _orchestrator is None:
        with _orchestrator_lock:
            if _orchestrator is None:
                from backend.app.db.session import SessionLocal

                _orchestrator = IndexingOrchestrator(session_factory=SessionLocal)
    return _orchestrator


def reset_indexing_orchestrator() -> None:
    """Drop the cached orchestrator (used by tests)."""
    global _orchestrator
    with _orchestrator_lock:
        _orchestrator = None
