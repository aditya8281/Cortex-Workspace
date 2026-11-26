"""Background tasks for memory and indexing operations.

Every task here does blocking work (file I/O, parsing, embedding, database
writes). Running that directly inside an ``async def`` blocked the event loop:
while a folder was indexing, the backend answered no requests at all and the
browser saw socket hang ups. The work therefore runs in a worker thread, with
its own database session, so the API stays responsive.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from backend.app.db.session import SessionLocal
from backend.app.services.awareness.repository import RepoScanner
from backend.app.services.memory.graph import GraphBuilder
from backend.app.services.memory.incremental_indexer import IncrementalIndexer
from backend.app.services.memory.manager import MemoryManager

logger = logging.getLogger(__name__)


async def embed_memory_task(ctx: dict, entry_id: int) -> dict[str, Any]:
    """Background task to embed a single memory entry."""

    def _run() -> dict[str, Any]:
        db = SessionLocal()
        try:
            manager = MemoryManager(db)
            entry = manager.get(entry_id)
            if not entry:
                return {"status": "error", "message": f"Entry {entry_id} not found"}
            manager.update(entry_id)
            return {"status": "success", "entry_id": entry_id}
        finally:
            db.close()

    try:
        return await asyncio.to_thread(_run)
    except Exception as e:
        logger.error("Failed to embed memory %d: %s", entry_id, e)
        return {"status": "error", "message": str(e)}


async def scan_repo_task(ctx: dict, repo_path: str, user_id: int | None = None) -> dict[str, Any]:
    """Background task to scan and index a repository."""

    def _run() -> dict[str, Any]:
        db = SessionLocal()
        try:
            scanner = RepoScanner(db)
            result = scanner.scan_repo(repo_path, user_id)
            return {
                "status": "success",
                "repo_id": result.repo_id,
                "files_scanned": result.files_scanned,
                "chunks_created": result.chunks_created,
            }
        finally:
            db.close()

    try:
        return await asyncio.to_thread(_run)
    except Exception as e:
        logger.error("Failed to scan repo %s: %s", repo_path, e)
        return {"status": "error", "message": str(e)}


async def bulk_embed_task(ctx: dict, entry_ids: list[int]) -> dict[str, Any]:
    """Background task to embed multiple memory entries."""

    def _run() -> dict[str, Any]:
        db = SessionLocal()
        try:
            manager = MemoryManager(db)
            success_count = 0
            error_count = 0

            for entry_id in entry_ids:
                try:
                    manager.update(entry_id)
                    success_count += 1
                except Exception as e:
                    logger.error("Failed to embed %d: %s", entry_id, e)
                    error_count += 1

            return {
                "status": "success",
                "total": len(entry_ids),
                "success": success_count,
                "errors": error_count,
            }
        finally:
            db.close()

    try:
        return await asyncio.to_thread(_run)
    except Exception as e:
        logger.error("Bulk embed failed: %s", e)
        return {"status": "error", "message": str(e)}


async def index_repo_task(ctx: dict, repo_id: int, force: bool = False) -> dict[str, Any]:
    """Background task to incrementally index a repository."""

    def _run() -> dict[str, Any]:
        db = SessionLocal()
        try:
            indexer = IncrementalIndexer(db)
            result = indexer.index_repo(repo_id, force=force)
            documents = _index_repo_documents(db, repo_id, force=force)
            return {
                "status": "success",
                "repo_id": result.repo_id,
                "files_scanned": result.files_scanned,
                "files_indexed": result.files_indexed,
                "files_skipped": result.files_skipped,
                "chunks_created": result.chunks_created,
                "documents_indexed": documents,
            }
        finally:
            db.close()

    try:
        return await asyncio.to_thread(_run)
    except Exception as e:
        logger.error("Failed to index repo %d: %s", repo_id, e)
        return {"status": "error", "message": str(e)}


def _index_repo_documents(db, repo_id: int, force: bool = False) -> int:
    """Index the non-code files of a repository as documents.

    The code indexer only walks source-code extensions, so PDFs, spreadsheets,
    plain text and other documents were silently skipped. This routes them
    through the document indexer (which parses them) and records the repo
    owner so retrieval stays scoped to that user.
    """
    from pathlib import Path

    from backend.app.models.awareness.repo_index import RepoIndex
    from backend.app.services.memory.document_indexer import DocumentIndexer
    from backend.app.services.memory.incremental_indexer import SKIP_DIRS, TRACKED_EXTENSIONS

    repo = db.get(RepoIndex, repo_id)
    if repo is None:
        return 0
    root = Path(repo.repo_path)
    if not root.is_dir():
        return 0

    indexer = DocumentIndexer(db)
    indexed = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name.startswith("."):
            continue
        # Skip files in ignored directories
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() in TRACKED_EXTENSIONS:
            continue  # handled by the code indexer
        try:
            if indexer.index_file(str(path), force=force, user_id=repo.user_id):
                indexed += 1
        except Exception as exc:
            logger.warning("Document indexing failed for %s: %s", path, exc)
    return indexed


async def cleanup_working_memory_task(ctx: dict) -> dict[str, Any]:
    """Background task to clean up expired working memory items.

    Runs periodically via cron to remove expired items from all sessions.
    """

    def _run() -> dict[str, Any]:
        db = SessionLocal()
        try:
            from sqlalchemy import distinct

            from backend.app.models.memory.working_memory import WorkingMemory
            from backend.app.services.memory.working import WorkingMemoryService

            total_removed = 0
            # Get all unique (user_id, session_id) pairs from working memory
            pairs = (
                db.query(distinct(WorkingMemory.user_id), distinct(WorkingMemory.session_id))
                .filter(WorkingMemory.expires_at < datetime.now(timezone.utc))
                .all()
            )

            for user_id, session_id in pairs:
                service = WorkingMemoryService(db)
                count = service.cleanup_expired(user_id, session_id)
                total_removed += count

            return {"status": "success", "total_removed": total_removed}
        finally:
            db.close()

    try:
        return await asyncio.to_thread(_run)
    except Exception as e:
        logger.error("Failed to cleanup working memory: %s", e)
        return {"status": "error", "message": str(e)}


async def build_graph_task(ctx: dict, repo_id: int) -> dict[str, Any]:
    """Background task to build the knowledge graph for a repository."""

    def _run() -> dict[str, Any]:
        db = SessionLocal()
        try:
            builder = GraphBuilder(db)
            result = builder.build_graph(repo_id)
            return {
                "status": "success",
                "repo_id": repo_id,
                "nodes_created": result.nodes_created,
                "edges_created": result.edges_created,
            }
        finally:
            db.close()

    try:
        return await asyncio.to_thread(_run)
    except Exception as e:
        logger.error("Failed to build graph for repo %d: %s", repo_id, e)
        return {"status": "error", "message": str(e)}
