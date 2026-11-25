"""Shared security utilities for awareness endpoints.

Avoids circular imports: this module imports nothing from ``backend.app.api.v1``
and is safe for any awareness endpoint to import.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException


def validate_scan_path(raw_path: str, require_exists: bool = True) -> Path:
    """Resolve *raw_path* to an absolute path.

    The user may point Cortex at any folder on their machine — the app runs
    with their own privileges and the path is their own explicit choice — so
    the only requirement is that the path exists.

    Args:
        raw_path: User-supplied filesystem path.
        require_exists: If True (default), also reject paths not on disk.

    Returns:
        The resolved, absolute Path on success.
    Raises HTTPException(422) when (and *require_exists* is True) the path
    does not exist on disk.
    """
    resolved = Path(raw_path).expanduser().resolve()
    if require_exists and not resolved.exists():
        raise HTTPException(status_code=422, detail=f"Path does not exist: {raw_path}")
    return resolved
