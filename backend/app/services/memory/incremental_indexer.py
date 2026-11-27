"""Incremental indexer — only re-indexes files that changed since last scan."""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.core.vector_db import get_vector_db
from backend.app.models.awareness.file_index import IndexedFile
from backend.app.models.awareness.repo_index import CodeChunk, RepoIndex
from backend.app.services.intelligence.chunker import (
    CORTEXIGNORE,
    SKIP_DIRS,
    Chunk,
    chunk_code,
    chunk_text,
    detect_language,
)
from backend.app.services.intelligence.embedding_service import get_embedding_service
from backend.app.services.memory.indexing_rules import IndexingRules

logger = logging.getLogger(__name__)

CODE_COLLECTION = "cortex_code"
EMBED_BATCH_SIZE = 32
TRACKED_EXTENSIONS = {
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
    ".md",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
}


@dataclass
class IndexResult:
    repo_id: int
    files_scanned: int = 0
    files_indexed: int = 0
    files_skipped: int = 0
    files_deleted: int = 0
    files_errors: int = 0
    chunks_created: int = 0
    languages: dict[str, int] = field(default_factory=dict)
    status: str = "completed"


class IncrementalIndexer:
    """Index repositories with hash-based change detection."""

    def __init__(self, db: Session):
        self.db = db

    def index_repo(self, repo_id: int, force: bool = False, rules: IndexingRules | None = None) -> IndexResult:
        """Index only changed files in a repository.

        Args:
            repo_id: ID of the RepoIndex record.
            force: If True, re-index all files regardless of hash.
        """
        repo = self.db.query(RepoIndex).filter(RepoIndex.id == repo_id).first()
        if not repo:
            raise ValueError(f"Repo {repo_id} not found")

        path = Path(repo.repo_path)
        if not path.is_dir():
            raise ValueError(f"Repository path does not exist: {repo.repo_path}")

        existing_files = {
            f.file_path: f for f in self.db.query(IndexedFile).filter(IndexedFile.repo_id == repo_id).all()
        }

        all_files = self._walk_repository(path, rules=rules)
        current_files: dict[str, Path] = {}
        for file_path in all_files:
            rel = str(file_path.relative_to(path))
            current_files[rel] = file_path

        languages: dict[str, int] = {}
        result = IndexResult(repo_id=repo_id)

        for rel_path, file_path in current_files.items():
            result.files_scanned += 1
            lang = detect_language(str(file_path))
            if lang:
                languages[lang] = languages.get(lang, 0) + 1

            existing = existing_files.get(rel_path)

            # --- Mtime/size pre-filter ---
            try:
                stat = file_path.stat()
            except OSError:
                result.files_errors += 1
                if existing:
                    existing.status = "error"
                continue

            if not force and existing and existing.mtime == stat.st_mtime and existing.file_size == stat.st_size:
                result.files_skipped += 1
                continue

            # --- Hash check (only if mtime/size changed) ---
            current_hash = self._file_hash(file_path)

            if not force and existing and existing.file_hash == current_hash:
                # File content unchanged — just update stat metadata
                existing.mtime = stat.st_mtime
                existing.file_size = stat.st_size
                result.files_skipped += 1
                continue

            try:
                chunks = self._index_file(file_path, rel_path, lang)
                chunk_count = len(chunks)

                if existing:
                    existing.file_hash = current_hash
                    existing.file_size = stat.st_size
                    existing.mtime = stat.st_mtime
                    existing.last_indexed_at = datetime.now(timezone.utc)
                    existing.chunk_count = chunk_count
                    existing.status = "indexed"
                else:
                    self.db.add(
                        IndexedFile(
                            repo_id=repo_id,
                            file_path=rel_path,
                            file_hash=current_hash,
                            file_size=stat.st_size,
                            mtime=stat.st_mtime,
                            last_indexed_at=datetime.now(timezone.utc),
                            chunk_count=chunk_count,
                            status="indexed",
                        )
                    )

                # Commit per file to avoid losing all progress on partial failure
                self.db.commit()

                result.files_indexed += 1
                result.chunks_created += chunk_count
            except Exception as exc:
                self.db.rollback()
                logger.warning("Index error (incr): %s — %s", rel_path, exc)
                result.files_errors += 1
                if existing:
                    existing.status = "error"

        result.languages = languages

        # --- Re-scan current files before stale cleanup to avoid race ---
        # A file could have been added/removed during indexing.
        # Re-walk to get fresh view before determining what's stale.
        all_files_fresh = self._walk_repository(path, rules=rules)
        current_files_fresh: dict[str, Path] = {}
        for file_path in all_files_fresh:
            rel = str(file_path.relative_to(path))
            current_files_fresh[rel] = file_path

        # --- Deleted file cleanup (using fresh snapshot) ---
        stale_files = set(existing_files.keys()) - set(current_files_fresh.keys())
        for stale_path in stale_files:
            existing = existing_files[stale_path]
            self._remove_file(existing)
            result.files_deleted += 1

        repo.total_files = result.files_scanned
        # Count the chunks the repo actually holds. Using chunks_created
        # reset the total to 0 whenever a re-index skipped unchanged files.
        repo.total_chunks = self.db.query(func.count(CodeChunk.id)).filter(CodeChunk.repo_id == repo_id).scalar() or 0
        repo.last_indexed_at = datetime.now(timezone.utc)
        repo.status = "completed"
        self.db.commit()

        logger.info(
            "Indexed repo %d: %d indexed, %d skipped, %d deleted, %d errors, %d chunks",
            repo_id,
            result.files_indexed,
            result.files_skipped,
            result.files_deleted,
            result.files_errors,
            result.chunks_created,
        )
        return result

    def _remove_file(self, indexed_file: IndexedFile) -> None:
        """Remove a stale IndexedFile and all its associated data."""
        rel_path = indexed_file.file_path

        # Collect embedding IDs from old chunks (batch query)
        old_chunks = (
            self.db.query(CodeChunk)
            .filter(
                CodeChunk.repo_id == indexed_file.repo_id,
                CodeChunk.file_path == rel_path,
            )
            .all()
        )
        embedding_ids: list[str] = [c.embedding_id for c in old_chunks if c.embedding_id]

        # Batch delete vector DB entries
        if embedding_ids:
            try:
                vdb = get_vector_db()
                vdb.delete(CODE_COLLECTION, embedding_ids)
            except Exception as exc:
                logger.warning("Failed to delete vectors for %s: %s", rel_path, exc)

        # Batch delete CodeChunk records
        for chunk in old_chunks:
            self.db.delete(chunk)

        # Delete the IndexedFile record
        self.db.delete(indexed_file)
        self.db.flush()
        logger.info("Removed stale file: %s (%d chunks, %d vectors)", rel_path, len(old_chunks), len(embedding_ids))

    def _walk_repository(self, path: Path, rules: IndexingRules | None = None) -> list[Path]:
        """Walk repository files, skipping ignored directories.

        If rules is provided, applies additional IndexingRules filtering.
        Symlinks are followed only if explicitly enabled, and all resolved paths
        are verified to stay within the repository root to prevent escape.
        """
        follow_symlinks = bool(rules and rules._config and rules._config.follow_symlinks)
        repo_root = path.resolve()
        files: list[Path] = []
        for root, dirs, filenames in os.walk(path, followlinks=follow_symlinks):
            # Prune ignored directories
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not (Path(root) / d / CORTEXIGNORE).exists()]
            for filename in filenames:
                file_path = Path(root) / filename
                # Symlink containment check: ensure resolved path stays within repo
                try:
                    resolved = file_path.resolve()
                    if not resolved.is_relative_to(repo_root):
                        logger.debug("Skipping symlink outside repo root: %s -> %s", file_path, resolved)
                        continue
                except (OSError, ValueError):
                    # If we can't resolve, skip to be safe
                    continue
                if file_path.is_file() and file_path.suffix in TRACKED_EXTENSIONS:
                    if rules and not rules.should_index(str(file_path), str(path)):
                        continue
                    files.append(file_path)
        return sorted(files)

    def _file_hash(self, path: Path) -> str:
        """Compute SHA-256 hash of file contents using chunked reading to avoid OOM."""
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def index_file(self, file_path: str, repo_id: int, user_id: int | None = None) -> bool:
        """Index a single code file.

        Args:
            file_path: Absolute or relative path to the file.
            repo_id: ID of the repository this file belongs to.
            user_id: Optional user ID for ownership.

        Returns:
            True if file was indexed, False if skipped or error.
        """
        path = Path(file_path)
        if not path.is_file():
            return False

        # Compute relative path from repo root
        repo = self.db.query(RepoIndex).filter(RepoIndex.id == repo_id).first()
        if not repo:
            logger.warning("Repo %d not found for file %s", repo_id, file_path)
            return False

        try:
            rel_path = str(path.relative_to(repo.repo_path))
        except ValueError:
            # File not under repo root, use absolute path
            rel_path = str(path)

        lang = detect_language(str(path))
        chunks = self._index_file(path, rel_path, lang)
        return len(chunks) > 0

    def _index_file(self, file_path: Path, rel_path: str, lang: str | None) -> list[Chunk]:
        """Index a single file: chunk, embed, store in vector DB."""
        # Check file size to prevent OOM - skip files larger than 10MB
        try:
            file_size = file_path.stat().st_size
        except OSError as exc:
            raise ValueError(f"Cannot stat {file_path}: {exc}") from exc

        MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB
        if file_size > MAX_FILE_SIZE:
            logger.warning("Skipping large file %s (%d bytes > %d bytes)", rel_path, file_size, MAX_FILE_SIZE)
            return []

        try:
            content = file_path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            raise ValueError(f"Cannot read {file_path}: {exc}") from exc

        chunks = chunk_text(content, rel_path) if lang in {"markdown", "text"} else chunk_code(content, rel_path)

        if not chunks:
            return []

        # Remove old chunks for this file
        old_chunks = self.db.query(CodeChunk).filter(CodeChunk.file_path == rel_path).all()
        if old_chunks:
            embedding_ids = [c.embedding_id for c in old_chunks if c.embedding_id]
            if embedding_ids:
                vdb = get_vector_db()
                vdb.delete(CODE_COLLECTION, embedding_ids)
            for c in old_chunks:
                self.db.delete(c)
            self.db.flush()

        # Create new chunk records
        repo_id = self._get_repo_id_for_file(rel_path)

        db_chunks: list[CodeChunk] = []
        for ch in chunks:
            chunk = CodeChunk(
                repo_id=repo_id,
                file_path=ch.file_path,
                chunk_index=ch.chunk_index,
                content=ch.content,
                language=ch.language,
                symbol_type=ch.symbol_type,
                symbol_name=ch.symbol_name,
                start_line=ch.start_line,
                end_line=ch.end_line,
            )
            self.db.add(chunk)
            db_chunks.append(chunk)
        self.db.flush()

        # Embed and store in vector DB — on failure, rollback DB changes
        try:
            self._embed_chunks(db_chunks)
        except Exception:
            self.db.rollback()
            raise

        return chunks

    def _get_repo_id_for_file(self, rel_path: str) -> int:
        """Find the repo_id that owns this file path."""
        result = (
            self.db.query(IndexedFile.repo_id)
            .filter(IndexedFile.file_path == rel_path)
            .order_by(IndexedFile.id.desc())
            .first()
        )
        if result:
            return result[0]
        repo = self.db.query(RepoIndex).order_by(RepoIndex.id.desc()).first()
        if repo:
            return repo.id
        raise ValueError(f"No repository found for file path: {rel_path}")

    def _embed_chunks(self, chunks: list[CodeChunk]) -> None:
        """Embed a batch of code chunks and store in vector DB."""
        embedding_svc = get_embedding_service()
        vdb = get_vector_db()

        batch: list[CodeChunk] = []
        for chunk in chunks:
            batch.append(chunk)
            if len(batch) >= EMBED_BATCH_SIZE:
                self._embed_batch(batch, embedding_svc, vdb)
                batch.clear()

        if batch:
            self._embed_batch(batch, embedding_svc, vdb)

    def _embed_batch(self, chunks: list[CodeChunk], embedding_svc, vdb) -> None:
        """Embed a batch of code chunks and store in vector DB.

        embedding_id is set on chunks ONLY after successful upsert to avoid
        orphaned embedding_ids if upsert fails.
        """
        texts = [c.content for c in chunks]
        vectors = embedding_svc.embed_batch(texts)

        points = []
        for chunk, vector in zip(chunks, vectors, strict=True):
            embedding_id = embedding_svc.compute_embedding_id(
                chunk.content, file_path=chunk.file_path, chunk_index=chunk.chunk_index
            )
            points.append(
                {
                    "id": embedding_id,
                    "vector": vector,
                    "payload": {
                        "repo_id": chunk.repo_id,
                        "chunk_id": chunk.id,
                        "file_path": chunk.file_path,
                        "content": chunk.content,
                        "language": chunk.language,
                        "symbol_type": chunk.symbol_type,
                        "symbol_name": chunk.symbol_name,
                        "start_line": chunk.start_line,
                        "end_line": chunk.end_line,
                    },
                }
            )

        if points:
            vdb.upsert(CODE_COLLECTION, points)

        # Only set embedding_id on chunks AFTER successful upsert
        for chunk, point in zip(chunks, points, strict=True):
            chunk.embedding_id = point["id"]

        self.db.flush()
