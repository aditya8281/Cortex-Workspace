"""Unit tests for awareness scan-path validation."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import HTTPException

from backend.app.api.v1.awareness._security import validate_scan_path


class TestValidateScanPath:
    """Path-traversal and existence checks for scan endpoints."""

    def test_accepts_existing_directory(self, tmp_path: Path) -> None:
        resolved = validate_scan_path(str(tmp_path))
        assert resolved == tmp_path.resolve()

    def test_rejects_parent_traversal(self) -> None:
        with pytest.raises(HTTPException) as exc:
            validate_scan_path("../etc")
        assert exc.value.status_code == 422

    def test_rejects_traversal_in_middle(self, tmp_path: Path) -> None:
        with pytest.raises(HTTPException) as exc:
            validate_scan_path(f"{tmp_path}/foo/../../bar")
        assert exc.value.status_code == 422

    def test_rejects_backslash_traversal(self) -> None:
        with pytest.raises(HTTPException) as exc:
            validate_scan_path("..\\windows")
        assert exc.value.status_code == 422

    def test_rejects_missing_path_by_default(self, tmp_path: Path) -> None:
        with pytest.raises(HTTPException) as exc:
            validate_scan_path(str(tmp_path / "does-not-exist"))
        assert exc.value.status_code == 422

    def test_allows_missing_path_when_not_required(self, tmp_path: Path) -> None:
        target = tmp_path / "does-not-exist"
        assert validate_scan_path(str(target), require_exists=False) == target.resolve()
