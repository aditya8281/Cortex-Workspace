"""Indexing orchestrator — routes file changes to the correct indexer."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from sqlalchemy.orm import Session

from backend.app.services.awareness.file_watcher import FileChange, FileWatcherV2, get_file_watcher_v2
from backend.app.services.memory.document_indexer import DocumentIndexer
from backend.app.services.memory.incremental_indexer import IncrementalIndexer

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


class CodeIndexerProtocol(Protocol):
    """Protocol for code indexers that can index individual files."""

    def index_file(self, file_path: str, repo_id: int, user_id: int | None = None) -> bool:
        """Index a single code file."""
        ...


def _default_code_indexer_factory(session_factory: Callable[[], Session]) -> IncrementalIndexer:
    """Create an IncrementalIndexer for code files."""
    return IncrementalIndexer(session_factory())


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
        code_indexer: CodeIndexerProtocol | None = None,
    ):
        self._session_factory = session_factory
        self._db = db
        self._doc_indexer = document_indexer
        self._code_indexer = code_indexer
        self._watcher = file_watcher or get_file_watcher_v2()
        self._watcher.set_callback(self._handle_change)

        # If no code indexer provided but session_factory is available, create default
        if self._code_indexer is None and self._session_factory is not None:
            try:
                self._code_indexer = _default_code_indexer_factory(self._session_factory)
            except Exception as exc:
                logger.warning("Failed to create default code indexer: %s", exc)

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

        # Handle code files
        if ext in CODE_EXTENSIONS:
            if self._code_indexer is not None:
                try:
                    # For code files, we need a repo_id. Try to resolve from path.
                    repo_id = self._resolve_repo_id(change.path)
                    user_id = self._resolve_user_id(None, change.path)
                    self._code_indexer.index_file(change.path, repo_id=repo_id, user_id=user_id)
                    logger.debug("Indexed code change: %s", change.path)
                except Exception:
                    logger.exception("Failed to index code change: %s", change.path)
            else:
                logger.debug("Code change detected but no code indexer available: %s", change.path)
            return

        # Handle document files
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

    def _resolve_repo_id(self, file_path: str) -> int:
        """Find the repo_id that owns this file path."""
        if self._session_factory is None:
            raise ValueError("No session factory available to resolve repo_id")
        session = self._session_factory()
        try:
            from backend.app.models.awareness.repo_index import RepoIndex
            from backend.app.models.memory.indexed_file import IndexedFile

            # Try to find repo from indexed file
            result = (
                session.query(IndexedFile.repo_id)
                .filter(IndexedFile.file_path == file_path)
                .order_by(IndexedFile.id.desc())
                .first()
            )
            if result:
                return result[0]

            # Fallback: find repo by path prefix
            repos = session.query(RepoIndex).all()
            for repo in repos:
                if file_path.startswith(repo.repo_path):
                    return repo.id

            # Last resort: most recent repo
            latest_repo: RepoIndex | None = session.query(RepoIndex).order_by(RepoIndex.id.desc()).first()
            if latest_repo is not None:
                return latest_repo.id

            raise ValueError(f"No repository found for file path: {file_path}")
        finally:
            session.close()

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
