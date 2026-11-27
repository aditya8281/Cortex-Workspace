"""Event-driven file watcher using watchdog for OS-level filesystem events."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer as _Observer
from watchdog.observers.api import ObservedWatch

from backend.app.services.intelligence.chunker import SKIP_DIRS
from backend.app.services.memory.incremental_indexer import TRACKED_EXTENSIONS

if TYPE_CHECKING:
    from watchdog.observers import Observer
else:
    Observer = _Observer

logger = logging.getLogger(__name__)


@dataclass
class FileChange:
    path: str
    event_type: str  # "created", "modified", "deleted", "moved"
    old_path: str | None = None
    timestamp: float = field(default_factory=time.time)


class _ChangeHandler(FileSystemEventHandler):
    """Translates watchdog events into :class:`FileChange` notifications.

    Debounce semantics: events are *delayed*, never dropped.  Rapid bursts on
    the same path are coalesced — the newest event wins — and delivered once
    the path has been quiet for ``debounce_seconds``.
    """

    def __init__(self, dispatch: Callable[[FileChange], None], debounce_seconds: float = 2.0):
        self._dispatch = dispatch
        self._debounce = debounce_seconds
        self._pending: dict[str, FileChange] = {}
        self._timers: dict[str, threading.Timer] = {}
        self._lock = threading.Lock()

    def _should_ignore(self, path: str) -> bool:
        """Check if path should be ignored (exact directory name match).

        Only ignores if a parent directory name exactly matches a SKIP_DIR.
        Does not match partial names (e.g., "node_modules" won't match "node_modules_extra").
        """
        path_obj = Path(path)
        # Check each parent directory name for exact match against SKIP_DIRS
        for parent in path_obj.parents:
            if parent.name in SKIP_DIRS:
                return True
        # Also check the file/directory name itself
        return path_obj.name in SKIP_DIRS

    def _schedule(self, change: FileChange) -> None:
        if self._should_ignore(change.path):
            return

        # Check if this is a code file (tracked extension) - bypass debounce for code files
        path_obj = Path(change.path)
        is_code_file = path_obj.suffix in TRACKED_EXTENSIONS
        debounce = 0.0 if is_code_file else self._debounce

        if debounce <= 0:
            self._deliver(change)
            return

        with self._lock:
            self._pending[change.path] = change
            existing = self._timers.pop(change.path, None)
            if existing is not None:
                existing.cancel()
            timer = threading.Timer(debounce, self._flush, args=(change.path,))
            timer.daemon = True
            self._timers[change.path] = timer
            timer.start()

    def _flush(self, path: str) -> None:
        with self._lock:
            change = self._pending.pop(path, None)
            self._timers.pop(path, None)
        if change is not None:
            self._deliver(change)

    def _deliver(self, change: FileChange) -> None:
        try:
            self._dispatch(change)
        except Exception:
            logger.exception("File change callback failed for %s", change.path)

    def cancel_pending(self) -> None:
        """Cancel any scheduled (not yet delivered) notifications."""
        with self._lock:
            timers = list(self._timers.values())
            self._timers.clear()
            self._pending.clear()
        for timer in timers:
            timer.cancel()

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory and event.src_path is not None:
            self._schedule(FileChange(path=str(event.src_path), event_type="created"))

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory and event.src_path is not None:
            self._schedule(FileChange(path=str(event.src_path), event_type="modified"))

    def on_deleted(self, event: FileSystemEvent) -> None:
        if not event.is_directory and event.src_path is not None:
            self._schedule(FileChange(path=str(event.src_path), event_type="deleted"))

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory and event.src_path is not None and event.dest_path is not None:
            self._schedule(
                FileChange(
                    path=str(event.dest_path),
                    event_type="moved",
                    old_path=str(event.src_path),
                )
            )


class FileWatcherV2:
    """Event-driven file watcher using watchdog for OS-level filesystem events."""

    def __init__(self, debounce_seconds: float = 2.0):
        self._observer: "Observer | None" = None  # type: ignore[valid-type]  # noqa: UP037
        self._watched: dict[str, bool] = {}
        self._watch_handles: dict[str, ObservedWatch] = {}
        self._handlers: dict[str, _ChangeHandler] = {}
        self._debounce = debounce_seconds
        self._on_change: Callable[[FileChange], None] | None = None

    def set_callback(self, callback: Callable[[FileChange], None]) -> None:
        self._on_change = callback

    def watch(self, repo_path: str) -> bool:
        if not self._observer:
            self._observer = Observer()

        if repo_path in self._watched:
            return False

        path = Path(repo_path)
        if not path.exists():
            logger.warning("Path does not exist: %s", repo_path)
            return False

        # Dispatch resolves the callback at event time, so a callback
        # registered *after* watch() still receives events.
        handler = _ChangeHandler(self._dispatch, self._debounce)
        try:
            watch_handle = self._observer.schedule(handler, str(path), recursive=True)
        except Exception:
            logger.exception("Failed to schedule watch for %s", repo_path)
            return False

        self._handlers[repo_path] = handler
        self._watch_handles[repo_path] = watch_handle
        self._watched[repo_path] = True
        logger.info("Watching: %s", repo_path)
        return True

    def unwatch(self, repo_path: str) -> bool:
        if repo_path not in self._watched:
            return False

        handler = self._handlers.pop(repo_path, None)
        if handler is not None:
            handler.cancel_pending()

        watch_handle = self._watch_handles.pop(repo_path, None)
        if self._observer is not None and watch_handle is not None:
            try:
                self._observer.unschedule(watch_handle)
            except Exception:
                logger.warning("Failed to unschedule watch for %s", repo_path, exc_info=True)

        del self._watched[repo_path]
        logger.info("Stopped watching: %s", repo_path)
        return True

    def start(self) -> None:
        """Start the observer.

        Never replaces an existing observer — doing so would orphan any
        watches scheduled before ``start()`` was called.
        """
        if self._observer is None:
            self._observer = Observer()
        if self._observer.is_alive():
            return
        self._observer.start()
        logger.debug("File watcher started")

    def stop(self) -> None:
        observer = self._observer
        if observer is None:
            return

        for handler in list(self._handlers.values()):
            handler.cancel_pending()

        if observer.is_alive():
            observer.stop()
            observer.join(timeout=5.0)
            if observer.is_alive():
                logger.warning("File watcher did not stop within timeout — keeping watch state")
                return
            logger.debug("File watcher stopped")

        try:
            observer.unschedule_all()
        except Exception:
            logger.warning("Failed to release OS watches", exc_info=True)

        self._observer = None
        self._watched.clear()
        self._watch_handles.clear()
        self._handlers.clear()

    @property
    def is_running(self) -> bool:
        observer = self._observer
        if observer is None:
            return False
        is_alive = getattr(observer, "is_alive", None)
        if not callable(is_alive):
            return False
        return bool(is_alive())

    @property
    def watched_count(self) -> int:
        return len(self._watched)

    def is_watching(self, repo_path: str) -> bool:
        """Is this path currently watched?"""
        return repo_path in self._watched

    def _dispatch(self, change: FileChange) -> None:
        """Resolve the active callback at event time."""
        callback = self._on_change
        if callback is None:
            self._default_handler(change)
            return
        try:
            callback(change)
        except Exception:
            logger.exception("File change callback failed for %s", change.path)

    @staticmethod
    def _default_handler(change: FileChange) -> None:
        logger.info("File change: %s %s", change.event_type, change.path)


_file_watcher_v2: FileWatcherV2 | None = None
_file_watcher_v2_lock = threading.Lock()


def get_file_watcher_v2() -> FileWatcherV2:
    """Get or create the global FileWatcherV2 instance.

    Thread-safe: Uses double-checked locking pattern with threading.Lock.
    Safe for concurrent synchronous calls from multiple threads.

    Async-safety note: This function is synchronous and uses threading.Lock,
    which is NOT compatible with asyncio event loops. If called from multiple
    async tasks concurrently, it may block the event loop. For async contexts,
    consider initializing the watcher at startup (e.g., in lifespan) rather
    than lazily on first use.
    """
    global _file_watcher_v2
    if _file_watcher_v2 is None:
        with _file_watcher_v2_lock:
            if _file_watcher_v2 is None:
                _file_watcher_v2 = FileWatcherV2()
    return _file_watcher_v2
