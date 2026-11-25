"""Repository management API — CRUD, indexing, and graph operations."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.app.api.v1.awareness._security import validate_scan_path
from backend.app.core.db import get_current_user, get_db
from backend.app.models.awareness.repo_index import RepoIndex
from backend.app.models.interaction.user import User
from backend.app.schemas.developer.repository import (
    GraphBuildResponse,
    RepoCreateResponse,
    RepoDeleteResponse,
    RepoGetResponse,
    RepoIndexResponse,
    RepoIndexStatusResponse,
    RepoListResponse,
    RepoUpdateResponse,
)
from backend.app.services.memory.graph import GraphBuilder
from backend.app.services.memory.incremental_indexer import IncrementalIndexer
from backend.app.tasks.worker import enqueue_task

logger = logging.getLogger(__name__)

router = APIRouter()


class BrowseEntry(BaseModel):
    name: str
    path: str
    is_dir: bool = True
    size: int = 0
    child_dirs: int = 0
    child_files: int = 0


class BrowseResponse(BaseModel):
    path: str
    parent: str | None = None
    storage_root: str
    entries: list[BrowseEntry]


@router.get("/repos/browse", response_model=BrowseResponse)
def browse_directories(
    path: str | None = Query(None, max_length=2048),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List the folders a user can index.

    The default listing is the user's own storage root. An explicitly typed
    path must be within the user's storage root to prevent traversal.
    """
    from pathlib import Path

    from backend.app.api.v1.awareness._security import validate_scan_path
    from backend.app.services.memory.storage_registry import get_registry_for_user

    registry = get_registry_for_user(db, current_user.id)
    storage_root = Path(registry.storage_root).resolve() if registry else Path.home().resolve()

    if path:
        # Validate path is within storage_root to prevent traversal
        target = validate_scan_path(path, require_exists=False)
        try:
            target = target.resolve()
            # Ensure target is within storage_root
            if not target.is_relative_to(storage_root):
                raise HTTPException(status_code=403, detail="Path must be within storage root")
        except ValueError:
            raise HTTPException(status_code=403, detail="Path traversal not allowed")
    else:
        target = storage_root

    if not target.is_dir():
        # The user's own storage root may be missing (fresh account, cleaned
        # up by hand, restored from a backup) — recreate it rather than fail.
        if target == storage_root:
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise HTTPException(status_code=403, detail=f"Cannot create {target}: {exc}")
        else:
            raise HTTPException(status_code=404, detail=f"Not a directory: {target}")

    entries: list[BrowseEntry] = []
    try:
        for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if child.name.startswith("."):
                continue
            if child.is_dir():
                sub_dirs = 0
                sub_files = 0
                try:
                    for sub in child.iterdir():
                        if sub.name.startswith("."):
                            continue
                        if sub.is_dir():
                            sub_dirs += 1
                        else:
                            sub_files += 1
                except OSError:
                    pass
                entries.append(
                    BrowseEntry(
                        name=child.name,
                        path=str(child),
                        is_dir=True,
                        child_dirs=sub_dirs,
                        child_files=sub_files,
                    )
                )
            else:
                try:
                    size = child.stat().st_size
                except OSError:
                    size = 0
                entries.append(BrowseEntry(name=child.name, path=str(child), is_dir=False, size=size))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=f"Cannot read {target}: {exc}")

    parent = str(target.parent) if target != storage_root else None
    return BrowseResponse(
        path=str(target),
        parent=parent,
        storage_root=str(storage_root),
        entries=entries,
    )


class RepoCreatePayload(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    path: str = Field(min_length=1, max_length=2048)


class RepoUpdatePayload(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)


def _serialize_repo(repo: RepoIndex) -> dict:
    return {
        "id": repo.id,
        "user_id": repo.user_id,
        "repo_path": repo.repo_path,
        "repo_name": repo.repo_name,
        "primary_language": repo.primary_language,
        "total_files": repo.total_files,
        "total_chunks": repo.total_chunks,
        "last_indexed_at": repo.last_indexed_at.isoformat() if repo.last_indexed_at else None,
        "status": repo.status,
        "created_at": repo.created_at.isoformat() if repo.created_at else None,
        "updated_at": repo.updated_at.isoformat() if repo.updated_at else None,
    }


# ── Repository CRUD ─────────────────────────────────────────────


@router.get("/repos", response_model=RepoListResponse)
def list_repos(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List all repositories for the current user."""
    repos = db.query(RepoIndex).filter(RepoIndex.user_id == current_user.id).order_by(RepoIndex.updated_at.desc()).all()
    return {"repos": [_serialize_repo(r) for r in repos]}


@router.post("/repos", response_model=RepoCreateResponse)
def create_repo(
    payload: RepoCreatePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Register a new repository for indexing."""
    from pathlib import Path

    path = Path(payload.path).expanduser().resolve()
    if not path.is_dir():
        raise HTTPException(status_code=400, detail=f"Path is not a directory: {payload.path}")

    # Check for duplicate path — scoped to this user: two accounts may index
    # the same folder, and one user's row must not block another's.
    existing = (
        db.query(RepoIndex)
        .filter(RepoIndex.repo_path == str(path), RepoIndex.user_id == current_user.id)
        .first()
    )
    if existing:
        raise HTTPException(status_code=409, detail="Repository already registered")

    repo = RepoIndex(
        user_id=current_user.id,
        repo_path=str(path),
        repo_name=payload.name,
        status="pending",
    )
    db.add(repo)
    db.commit()
    db.refresh(repo)

    return {"status": "created", "repo": _serialize_repo(repo)}


@router.get("/repos/{repo_id}", response_model=RepoGetResponse)
def get_repo(
    repo_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get a specific repository."""
    repo = db.query(RepoIndex).filter(RepoIndex.id == repo_id).first()
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    if repo.user_id is not None and repo.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Repository not found")
    return {"repo": _serialize_repo(repo)}


@router.put("/repos/{repo_id}", response_model=RepoUpdateResponse)
def update_repo(
    repo_id: int,
    payload: RepoUpdatePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update repository metadata."""
    repo = db.query(RepoIndex).filter(RepoIndex.id == repo_id).first()
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    if repo.user_id is not None and repo.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Repository not found")

    if payload.name is not None:
        repo.repo_name = payload.name

    db.commit()
    db.refresh(repo)
    return {"status": "updated", "repo": _serialize_repo(repo)}


@router.delete("/repos/{repo_id}", response_model=RepoDeleteResponse)
def delete_repo(
    repo_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Delete a repository and its indexed data."""
    repo = db.query(RepoIndex).filter(RepoIndex.id == repo_id).first()
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    if repo.user_id is not None and repo.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Repository not found")

    db.delete(repo)
    db.commit()
    return {"status": "deleted"}


# ── Indexing ────────────────────────────────────────────────────


@router.post("/repos/{repo_id}/index", response_model=RepoIndexResponse)
async def index_repo(
    repo_id: int,
    force: bool = False,
    background: bool = True,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Trigger repository indexing (default: background task)."""
    repo = db.query(RepoIndex).filter(RepoIndex.id == repo_id).first()
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    if repo.user_id is not None and repo.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Repository not found")

    if background:
        job_id = await enqueue_task("index_repo_task", repo_id, force)
        return {"status": "queued", "job_id": job_id}

    # Synchronous indexing
    try:
        indexer = IncrementalIndexer(db)
        result = indexer.index_repo(repo_id, force=force)
        return {
            "status": "completed",
            "result": {
                "status": "completed",
                "files_scanned": result.files_scanned,
                "files_indexed": result.files_indexed,
                "files_skipped": result.files_skipped,
                "chunks_created": result.chunks_created,
            },
        }
    except Exception as e:
        logger.error("Indexing failed for repo %d: %s", repo_id, e)
        raise HTTPException(status_code=500, detail="Repository operation failed")


@router.get("/repos/{repo_id}/status", response_model=RepoIndexStatusResponse)
def index_status(
    repo_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get indexing status for a repository."""
    repo = db.query(RepoIndex).filter(RepoIndex.id == repo_id).first()
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    if repo.user_id is not None and repo.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Repository not found")

    from backend.app.models.awareness.file_index import IndexedFile

    files = db.query(IndexedFile).filter(IndexedFile.repo_id == repo_id).all()

    # Documents (PDF, DOCX, plain text, …) are indexed separately from code
    # chunks, so report them too — otherwise a repo full of documents looked
    # like it had indexed nothing.
    from backend.app.models.memory.document import Document, DocumentChunk

    repo_path = repo.repo_path
    # Ensure trailing slash for proper path containment check
    repo_path_with_slash = repo_path.rstrip("/") + "/"
    documents = (
        db.query(Document)
        .filter(
            Document.user_id == repo.user_id,
            # Use path containment check instead of prefix match to avoid
            # cross-repo leakage (e.g., /home/user/project matching /home/user/project_backup)
            Document.path.like(f"{repo_path_with_slash}%"),
            Document.deleted_at.is_(None),
        )
        .all()
    )
    document_chunks = (
        db.query(DocumentChunk)
        .filter(DocumentChunk.document_id.in_([d.id for d in documents]) if documents else DocumentChunk.id == -1)
        .count()
    )

    return {
        "repo_id": repo_id,
        "status": repo.status,
        "total_files": repo.total_files + len(documents),
        "total_chunks": repo.total_chunks + document_chunks,
        "indexed_files": len(files) + len(documents),
        "indexed": sum(1 for f in files if f.status == "indexed") + len(documents),
        "pending": sum(1 for f in files if f.status == "pending"),
        "errors": sum(1 for f in files if f.status == "error"),
        "documents_indexed": len(documents),
        "document_chunks": document_chunks,
        "last_indexed_at": repo.last_indexed_at.isoformat() if repo.last_indexed_at else None,
    }


# ── Repository Scanner (P02 awareness) ─────────────────────────


@router.post("/repos/scan", response_model=dict[str, Any])
def scan_repository_structure(
    repo_path: str = Query(..., min_length=1, max_length=1000),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Scan a repository and detect languages, framework, dependencies."""
    validate_scan_path(repo_path)
    from backend.app.services.awareness.repo_scanner import RepositoryScannerService

    service = RepositoryScannerService(db)
    repo = service.scan_repository(current_user.id, repo_path)
    return {
        "id": repo.id,
        "repo_path": repo.repo_path,
        "repo_name": repo.repo_name,
        "languages": repo.languages,
        "total_files": repo.total_files,
        "total_lines": repo.total_lines,
        "framework": repo.framework,
        "dependencies": repo.dependencies,
        "git_branch": repo.git_branch,
        "last_commit_hash": repo.last_commit_hash,
        "last_indexed": repo.last_indexed.isoformat() if repo.last_indexed else None,
    }


# ── Graph ───────────────────────────────────────────────────────


@router.post("/repos/{repo_id}/graph", response_model=GraphBuildResponse)
def build_graph(
    repo_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Build the knowledge graph for a repository."""
    repo = db.query(RepoIndex).filter(RepoIndex.id == repo_id).first()
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    if repo.user_id is not None and repo.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Repository not found")

    builder = GraphBuilder(db)
    result = builder.build_graph(repo_id)
    return {
        "status": "completed",
        "nodes_created": result.nodes_created,
        "edges_created": result.edges_created,
    }


@router.get("/repos/{repo_id}/graph", response_model=dict)
def get_graph(
    repo_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get the knowledge graph for a repository."""
    repo = db.query(RepoIndex).filter(RepoIndex.id == repo_id).first()
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    if repo.user_id is not None and repo.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Repository not found")

    builder = GraphBuilder(db)
    return builder.get_graph(repo_id)


@router.get("/repos/{repo_id}/graph/node/{node_id}", response_model=dict)
def get_node_context(
    repo_id: int,
    node_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get graph context for a specific node."""
    repo = db.query(RepoIndex).filter(RepoIndex.id == repo_id).first()
    if not repo:
        raise HTTPException(status_code=404, detail="Repository not found")
    if repo.user_id is not None and repo.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Repository not found")

    builder = GraphBuilder(db)
    context = builder.get_node_context(node_id)
    if not context:
        raise HTTPException(status_code=404, detail="Node not found")
    return context
