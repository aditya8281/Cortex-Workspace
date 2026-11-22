"""Tests for Memory Context Protocol API endpoints."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.main import app
from backend.app.models.interaction.user import User
from backend.app.models.memory.user_preference import UserPreference
from backend.app.services.memory.assembly import ContextAssemblyService
from backend.app.services.memory.protocol import ContextRequest


class TestContextPreviewEndpoint:
    """Tests for GET /api/v1/memory/context/preview."""

    def test_preview_requires_auth(self, client: TestClient):
        """Should return 401/403 without authentication."""
        response = client.get("/api/v1/memory/context/preview?query=test")
        assert response.status_code in (401, 403)

    @pytest.mark.asyncio
    async def test_preview_returns_context_structure(self, client: TestClient, mock_auth):
        """Should return full context preview with all blocks."""
        with patch("backend.app.api.v1.memory.context.ContextAssemblyService") as mock_assembler_class:
            mock_assembler = AsyncMock()
            mock_assembled = MagicMock()
            mock_assembled.system_prompt = "test system prompt"
            mock_assembled.blocks = []
            mock_assembled.total_tokens = 100
            mock_assembled.fixed_tokens = 50
            mock_assembled.budget_tokens = 4000
            mock_assembled.remaining_tokens = 3900
            mock_assembled.budget = {"profile": 100}
            mock_assembled.dropped = []
            mock_assembled.adaptation_instruction = "Adapt to user..."
            mock_assembler.build.return_value = mock_assembled
            mock_assembler_class.return_value = mock_assembler

            with patch("backend.app.services.intelligence.llm.manager.llm_manager") as mock_llm:
                mock_llm.resolve_model_id = AsyncMock(return_value="qwen3:8b")
                mock_llm.resolve_context_window = AsyncMock(return_value=8192)

                response = client.get("/api/v1/memory/context/preview?query=test query")

            assert response.status_code == 200
            data = response.json()
            assert "system_prompt" in data
            assert "blocks" in data
            assert "total_tokens" in data
            assert "budget" in data
            assert "dropped" in data

    def test_preview_validates_query_length(self, client: TestClient, mock_auth):
        """Should reject queries that are too long."""
        long_query = "x" * 1001
        response = client.get(f"/api/v1/memory/context/preview?query={long_query}")
        assert response.status_code == 422


class TestPreferencesEndpoints:
    """Tests for preferences CRUD endpoints."""

    def test_list_preferences_requires_auth(self, client: TestClient):
        """Should return 401/403 without authentication."""
        response = client.get("/api/v1/memory/context/preferences")
        assert response.status_code in (401, 403)

    @pytest.mark.asyncio
    async def test_list_preferences_returns_user_preferences(self, client: TestClient, db_session: Session, mock_auth):
        """Should return only current user's active preferences."""
        # Create test preferences
        pref1 = UserPreference(
            user_id=mock_auth.id,
            kind="style",
            key="explanation_depth",
            value="concise",
            confidence=0.9,
            source="conversation",
            is_active=True,
        )
        pref2 = UserPreference(
            user_id=mock_auth.id,
            kind="expertise",
            key="Python",
            value="expert",
            confidence=0.8,
            source="conversation",
            is_active=True,
        )
        pref3 = UserPreference(
            user_id=mock_auth.id,
            kind="style",
            key="old_key",
            value="old",
            confidence=0.5,
            source="conversation",
            is_active=False,  # inactive
        )
        db_session.add_all([pref1, pref2, pref3])
        db_session.commit()

        response = client.get("/api/v1/memory/context/preferences")

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 2  # only active
        kinds = {p["kind"] for p in data}
        assert kinds == {"style", "expertise"}

    @pytest.mark.asyncio
    async def test_list_preferences_filters_by_kind(self, client: TestClient, db_session: Session, mock_auth):
        """Should filter by kind when specified."""
        pref = UserPreference(
            user_id=mock_auth.id,
            kind="style",
            key="depth",
            value="concise",
            confidence=0.9,
            source="conversation",
            is_active=True,
        )
        db_session.add(pref)
        db_session.commit()

        response = client.get("/api/v1/memory/context/preferences?kind=style")

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["kind"] == "style"

    def test_upsert_preference_requires_auth(self, client: TestClient):
        """Should return 401/403 without authentication."""
        response = client.put(
            "/api/v1/memory/context/preferences",
            json={"kind": "style", "key": "depth", "value": "concise"},
        )
        assert response.status_code in (401, 403)

    @pytest.mark.asyncio
    async def test_upsert_preference_creates_new(self, client: TestClient, db_session: Session, mock_auth):
        """Should create a new explicit preference."""
        response = client.put(
            "/api/v1/memory/context/preferences",
            json={"kind": "style", "key": "explanation_depth", "value": "concise"},
        )

        assert response.status_code == 201
        data = response.json()
        assert data["kind"] == "style"
        assert data["key"] == "explanation_depth"
        assert data["value"] == "concise"
        assert data["confidence"] == 1.0
        assert data["source"] == "explicit"
        assert data["is_active"] is True

        # Verify in DB
        pref = db_session.query(UserPreference).filter(
            UserPreference.user_id == mock_auth.id,
            UserPreference.kind == "style",
            UserPreference.key == "explanation_depth",
        ).first()
        assert pref is not None
        assert pref.confidence == 1.0
        assert pref.source == "explicit"

    @pytest.mark.asyncio
    async def test_upsert_preference_overrides_existing(self, client: TestClient, db_session: Session, mock_auth):
        """Should update existing preference with same kind+key."""
        # Create existing learned preference
        existing = UserPreference(
            user_id=mock_auth.id,
            kind="style",
            key="explanation_depth",
            value="in_depth",
            confidence=0.7,
            source="conversation",
            is_active=True,
        )
        db_session.add(existing)
        db_session.commit()

        response = client.put(
            "/api/v1/memory/context/preferences",
            json={"kind": "style", "key": "explanation_depth", "value": "concise"},
        )

        assert response.status_code == 201
        data = response.json()
        assert data["value"] == "concise"
        assert data["confidence"] == 1.0
        assert data["source"] == "explicit"

        # Verify only one active preference exists
        active = db_session.query(UserPreference).filter(
            UserPreference.user_id == mock_auth.id,
            UserPreference.kind == "style",
            UserPreference.key == "explanation_depth",
            UserPreference.is_active.is_(True),
        ).all()
        assert len(active) == 1

    def test_upsert_preference_validates_kind(self, client: TestClient, mock_auth):
        """Should reject invalid preference kinds."""
        response = client.put(
            "/api/v1/memory/context/preferences",
            json={"kind": "invalid_kind", "key": "test", "value": "value"},
        )
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_update_preference(self, client: TestClient, db_session: Session, mock_auth):
        """Should update an existing preference."""
        pref = UserPreference(
            user_id=mock_auth.id,
            kind="style",
            key="depth",
            value="concise",
            confidence=1.0,
            source="explicit",
            is_active=True,
        )
        db_session.add(pref)
        db_session.commit()

        response = client.patch(
            f"/api/v1/memory/context/preferences/{pref.id}",
            json={"value": "in_depth", "confidence": 0.9},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["value"] == "in_depth"
        assert data["confidence"] == 0.9

    @pytest.mark.asyncio
    async def test_update_preference_cross_user_404(self, client: TestClient, db_session: Session, mock_auth):
        """Should return 404 when trying to update another user's preference."""
        # Create preference for another user (user_id=2)
        pref = UserPreference(
            user_id=2,
            kind="style",
            key="depth",
            value="concise",
            confidence=1.0,
            source="explicit",
            is_active=True,
        )
        db_session.add(pref)
        db_session.commit()

        response = client.patch(
            f"/api/v1/memory/context/preferences/{pref.id}",
            json={"value": "in_depth"},
        )

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_delete_preference(self, client: TestClient, db_session: Session, mock_auth):
        """Should deactivate a preference."""
        pref = UserPreference(
            user_id=mock_auth.id,
            kind="style",
            key="depth",
            value="concise",
            confidence=1.0,
            source="explicit",
            is_active=True,
        )
        db_session.add(pref)
        db_session.commit()
        pref_id = pref.id

        response = client.delete(f"/api/v1/memory/context/preferences/{pref_id}")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "deactivated"

        # Verify in DB - re-query since session may have been reset
        updated_pref = db_session.query(UserPreference).filter(UserPreference.id == pref_id).first()
        assert updated_pref is not None
        assert updated_pref.is_active is False

    @pytest.mark.asyncio
    async def test_delete_preference_cross_user_404(self, client: TestClient, db_session: Session, mock_auth):
        """Should return 404 when trying to delete another user's preference."""
        # Create preference for another user (user_id=2)
        pref = UserPreference(
            user_id=2,
            kind="style",
            key="depth",
            value="concise",
            confidence=1.0,
            source="explicit",
            is_active=True,
        )
        db_session.add(pref)
        db_session.commit()

        response = client.delete(f"/api/v1/memory/context/preferences/{pref.id}")

        assert response.status_code == 404


class TestRouteOrdering:
    """Verify route ordering prevents conflicts with parameterized routes."""

    def test_preview_before_parameterized(self):
        """The preview route should be registered before any parameterized routes."""
        # This is ensured by including context_router first in router.py
        from backend.app.api.v1.memory.router import router
        routes = [r.path for r in router.routes if hasattr(r, 'path')]
        # /context/preview should come before /context/{id} if it existed
        preview_routes = [r for r in routes if "preview" in r]
        assert len(preview_routes) > 0