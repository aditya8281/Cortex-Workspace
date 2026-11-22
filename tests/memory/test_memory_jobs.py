"""Tests for memory consolidation and backfill jobs."""

from __future__ import annotations

import asyncio
import sys
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.orm import Session

from backend.app.services.memory.jobs import (
    _CONSOLIDATION_BATCH_SIZE,
    _CONSOLIDATION_INTERVAL_SECONDS,
    background_jobs_enabled,
    cancel_memory_consolidation_tasks,
    run_memory_consolidation,
    start_memory_consolidation_job,
)


class TestBackgroundJobsEnabled:
    """Test the background_jobs_enabled function."""

    def test_returns_true_when_not_pytest(self):
        """Should return True when pytest is not in sys.modules."""
        with patch.dict(sys.modules, {}, clear=False):
            if "pytest" in sys.modules:
                del sys.modules["pytest"]
            assert background_jobs_enabled() is True

    def test_returns_false_when_pytest(self):
        """Should return False when pytest is in sys.modules."""
        sys.modules["pytest"] = MagicMock()
        try:
            assert background_jobs_enabled() is False
        finally:
            del sys.modules["pytest"]


class TestRunMemoryConsolidation:
    """Test the run_memory_consolidation function."""

    @pytest.mark.asyncio
    async def test_runs_in_fresh_session(self, db_session: Session):
        """Should use a fresh database session."""

        with patch("backend.app.services.memory.jobs.SessionLocal") as mock_session_local:
            mock_session_local.return_value = db_session
            with patch("backend.app.services.memory.jobs.MemoryConsolidator") as mock_consolidator_class:
                mock_consolidator = MagicMock()
                mock_consolidator.consolidate_user.return_value = MagicMock(
                    user_id=1,
                    duplicates_merged=0,
                    preferences_resolved=0,
                    memories_decayed=0,
                    preferences_decayed=0,
                    total_pruned=0,
                )
                mock_consolidator_class.return_value = mock_consolidator

                await run_memory_consolidation(user_id=1)

                mock_session_local.assert_called_once()
                # The session should be closed in the finally block
                db_session.close()

    @pytest.mark.asyncio
    async def test_processes_users_with_memories(self, db_session: Session):
        """Should process users who have active memories or preferences."""
        from backend.app.models.memory.long_term_memory import LongTermMemory

        with patch("backend.app.services.memory.jobs.SessionLocal") as mock_session_local:
            mock_session_local.return_value = db_session
            with patch("backend.app.services.memory.jobs.MemoryConsolidator") as mock_consolidator_class:
                mock_consolidator = MagicMock()
                mock_consolidator.consolidate_user.return_value = MagicMock(
                    user_id=1,
                    duplicates_merged=0,
                    preferences_resolved=0,
                    memories_decayed=0,
                    preferences_decayed=0,
                    total_pruned=0,
                )
                mock_consolidator_class.return_value = mock_consolidator

                # Create test data
                user_id = 1
                ltm = LongTermMemory(
                    user_id=user_id,
                    category="fact",
                    title="Test fact",
                    content="Test content",
                    confidence=0.8,
                    is_active=True,
                )
                db_session.add(ltm)
                db_session.commit()

                await run_memory_consolidation()

                mock_consolidator.consolidate_user.assert_called()


class TestPeriodicConsolidationJob:
    """Test the periodic consolidation job lifecycle."""

    def test_start_creates_task(self):
        """start_memory_consolidation_job should create an asyncio task."""
        import backend.app.services.memory.jobs as jobs_module

        # Reset the global task
        jobs_module._consolidation_task = None

        # Mock asyncio.create_task
        with patch("asyncio.create_task") as mock_create_task:
            mock_task = MagicMock()
            mock_task.done.return_value = False
            mock_create_task.return_value = mock_task

            start_memory_consolidation_job()

            mock_create_task.assert_called_once()
            assert jobs_module._consolidation_task is mock_task

    def test_start_idempotent(self):
        """Calling start twice should not create multiple tasks."""
        import backend.app.services.memory.jobs as jobs_module

        jobs_module._consolidation_task = None

        with patch("asyncio.create_task") as mock_create_task:
            mock_task = MagicMock()
            mock_task.done.return_value = False
            mock_create_task.return_value = mock_task

            start_memory_consolidation_job()
            start_memory_consolidation_job()

            # Should only create task once
            assert mock_create_task.call_count == 1

    @pytest.mark.asyncio
    async def test_cancel_stops_task(self):
        """cancel_memory_consolidation_tasks should cancel the running task."""
        import backend.app.services.memory.jobs as jobs_module

        # Create a real task that we can cancel
        async def dummy_coro():
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                pass

        real_task = asyncio.create_task(dummy_coro())
        await asyncio.sleep(0.01)  # Let it start
        jobs_module._consolidation_task = real_task

        await cancel_memory_consolidation_tasks()

        assert real_task.cancelled() or real_task.done()
        assert jobs_module._consolidation_task is None

    @pytest.mark.asyncio
    async def test_cancel_idempotent(self):
        """cancel_memory_consolidation_tasks should be idempotent."""
        import backend.app.services.memory.jobs as jobs_module

        jobs_module._consolidation_task = None

        # Should not raise
        await cancel_memory_consolidation_tasks()
        await cancel_memory_consolidation_tasks()

        assert jobs_module._consolidation_task is None


class TestConsolidationConstants:
    """Test consolidation configuration constants."""

    def test_interval_seconds(self):
        """Should be 600 seconds (10 minutes)."""
        assert _CONSOLIDATION_INTERVAL_SECONDS == 600

    def test_batch_size(self):
        """Should be 50 users per batch."""
        assert _CONSOLIDATION_BATCH_SIZE == 50


class TestJobIntegration:
    """Integration tests for job functions."""

    @pytest.mark.asyncio
    async def test_run_consolidation_user_scoping(self, db_session: Session):
        """Consolidation should only process the specified user when user_id provided."""
        from backend.app.models.memory.long_term_memory import LongTermMemory

        with patch("backend.app.services.memory.jobs.SessionLocal") as mock_session_local:
            mock_session_local.return_value = db_session
            with patch("backend.app.services.memory.jobs.MemoryConsolidator") as mock_consolidator_class:
                mock_consolidator = MagicMock()
                mock_report = MagicMock()
                mock_report.memories_decayed = 2
                mock_consolidator.consolidate_user.return_value = mock_report
                mock_consolidator_class.return_value = mock_consolidator

                # Create memories for user 1 and user 2
                ltm1 = LongTermMemory(
                    user_id=1, category="fact", title="User1 fact", content="content", confidence=0.8, is_active=True
                )
                ltm2 = LongTermMemory(
                    user_id=2, category="fact", title="User2 fact", content="content", confidence=0.8, is_active=True
                )
                db_session.add_all([ltm1, ltm2])
                db_session.commit()

                await run_memory_consolidation(user_id=1)

                # Should only consolidate user 1
                mock_consolidator.consolidate_user.assert_called_once_with(1)

    @pytest.mark.asyncio
    async def test_run_consolidation_all_users_when_no_user_id(self, db_session: Session):
        """Should process all users with memories when no user_id specified."""
        from backend.app.models.memory.long_term_memory import LongTermMemory
        from backend.app.models.memory.user_preference import UserPreference

        with patch("backend.app.services.memory.jobs.SessionLocal") as mock_session_local:
            mock_session_local.return_value = db_session
            with patch("backend.app.services.memory.jobs.MemoryConsolidator") as mock_consolidator_class:
                mock_consolidator = MagicMock()
                mock_report = MagicMock()
                mock_report.memories_decayed = 0
                mock_consolidator.consolidate_user.return_value = mock_report
                mock_consolidator_class.return_value = mock_consolidator

                # Create memories for multiple users
                ltm1 = LongTermMemory(
                    user_id=1, category="fact", title="User1 fact", content="content", confidence=0.8, is_active=True
                )
                ltm2 = LongTermMemory(
                    user_id=2, category="fact", title="User2 fact", content="content", confidence=0.8, is_active=True
                )
                pref = UserPreference(
                    user_id=3, kind="style", key="depth", value="concise", confidence=0.9, source="test", is_active=True
                )
                db_session.add_all([ltm1, ltm2, pref])
                db_session.commit()

                await run_memory_consolidation()

                # Should consolidate all three users (1, 2, 3)
                assert mock_consolidator.consolidate_user.call_count == 3
                called_users = [call[0][0] for call in mock_consolidator.consolidate_user.call_args_list]
                assert set(called_users) == {1, 2, 3}

    @pytest.mark.asyncio
    async def test_consolidation_uses_fresh_session_per_user(self, db_session: Session):
        """Each user's consolidation should be in the same transaction but separate users don't share state."""
        from backend.app.models.memory.long_term_memory import LongTermMemory

        with patch("backend.app.services.memory.jobs.SessionLocal") as mock_session_local:
            mock_session_local.return_value = db_session
            with patch("backend.app.services.memory.jobs.MemoryConsolidator") as mock_consolidator_class:
                mock_consolidator = MagicMock()
                mock_report = MagicMock()
                mock_report.memories_decayed = 0
                mock_consolidator.consolidate_user.return_value = mock_report
                mock_consolidator_class.return_value = mock_consolidator

                ltm1 = LongTermMemory(
                    user_id=1, category="fact", title="User1 fact", content="content", confidence=0.8, is_active=True
                )
                ltm2 = LongTermMemory(
                    user_id=2, category="fact", title="User2 fact", content="content", confidence=0.8, is_active=True
                )
                db_session.add_all([ltm1, ltm2])
                db_session.commit()

                await run_memory_consolidation()

                # The consolidator should be created once with the session
                mock_consolidator_class.assert_called_once()
                # But consolidate_user called for each user
                assert mock_consolidator.consolidate_user.call_count == 2

    @pytest.mark.asyncio
    async def test_handles_consolidation_failure_gracefully(self, db_session: Session):
        """Should log warning and continue if consolidation fails for a user."""
        from backend.app.models.memory.long_term_memory import LongTermMemory

        with patch("backend.app.services.memory.jobs.SessionLocal") as mock_session_local:
            mock_session_local.return_value = db_session
            with patch("backend.app.services.memory.jobs.MemoryConsolidator") as mock_consolidator_class:
                mock_consolidator = MagicMock()
                mock_consolidator.consolidate_user.side_effect = [Exception("DB error"), MagicMock(memories_decayed=0)]
                mock_consolidator_class.return_value = mock_consolidator

                ltm1 = LongTermMemory(
                    user_id=1, category="fact", title="User1 fact", content="content", confidence=0.8, is_active=True
                )
                ltm2 = LongTermMemory(
                    user_id=2, category="fact", title="User2 fact", content="content", confidence=0.8, is_active=True
                )
                db_session.add_all([ltm1, ltm2])
                db_session.commit()

                # Should not raise, should log warning and continue
                with patch("backend.app.services.memory.jobs.logger") as mock_logger:
                    await run_memory_consolidation()
                    mock_logger.warning.assert_called()

                # Should still try to consolidate second user
                assert mock_consolidator.consolidate_user.call_count == 2
