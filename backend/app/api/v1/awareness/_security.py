"""Shared security utilities for awareness endpoints.

Avoids circular imports: this module imports nothing from ``backend.app.api.v1``
and is safe for any awareness endpoint to import.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException


def validate_scan_path(raw_path: str, require_exists: bool = True) -> Path:
    """Resolve *raw_path* and reject path-traversal escape.

    Args:
        raw_path: User-supplied filesystem path.
        require_exists: If True (default), also reject paths not on disk.

    Returns the resolved, absolute Path on success.
    Raises HTTPException(422) if the path contains ``..`` escape
    or (when *require_exists* is True) does not exist on disk.
    """
    # Reject obvious path-traversal patterns
    parts = raw_path.replace("\\", "/").split("/")
    if ".." in parts:
        raise HTTPException(status_code=422, detail=f"Path traversal not allowed: {raw_path}")

    resolved = Path(raw_path).expanduser().resolve()
    if require_exists and not resolved.exists():
        raise HTTPException(status_code=422, detail=f"Path does not exist: {raw_path}")
    return resolved
