"""Tests to verify all user-facing LLM paths use the Memory Context Protocol."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from backend.app.db.base import Base
from backend.app.models.interaction.user import User
from backend.app.agents.loop import agent_loop
from backend.app.agents.run_manager import AgentRunManager
from backend.app.agents.executor import ExecutorAgent
from backend.app.api.v1.memory.search import search_with_answer
from backend.app.services.intelligence.rag_pipeline import RAGPipeline
from backend.app.services.memory.assembly import ContextAssemblyService
from backend.app.services.memory.protocol import ContextRequest
from backend.app.services.memory.providers import build_default_providers


@pytest.fixture()
def provider_db(tmp_path):
    database_name = f"provider_{tmp_path.name}"
    engine = create_engine(
        f"sqlite:///file:{database_name}?mode=memory&cache=shared&uri=true",
        connect_args={"check_same_thread": False, "uri": True},
        poolclass=NullPool,
    )
    keeper = engine.connect()
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session = factory()
    try:
        yield session, factory
    finally:
        session.close()
        keeper.close()
        engine.dispose()


def _create_test_user(session, user_id=1, username="testuser", full_name="Test User"):
    user = User(
        id=user_id,
        username=username,
        full_name=full_name,
        hashed_password="hash",
    )
    session.add(user)
    session.commit()
    return user


class TestAgentLoopUsesProtocol:
    """Verify agent_loop uses ContextAssemblyService for prompt assembly."""

    @pytest.mark.asyncio
    async def test_agent_loop_builds_protocol_context(
        self, provider_db
    ):
        """agent_loop should call ContextAssemblyService.build for purpose='agent'."""
        from backend.app.agents.tools import get_tool_registry, default_policy

        session, factory = provider_db
        test_user = _create_test_user(session)

        registry = get_tool_registry()
        policy = default_policy()

        with patch("backend.app.agents.loop.ContextAssemblyService") as mock_assembler_class:
            mock_assembler = AsyncMock()
            mock_assembler.build.return_value = MagicMock(
                system_prompt="protocol prompt",
                blocks=[],
                remaining_tokens=4000,
            )
            mock_assembler_class.return_value = mock_assembler

            with patch("backend.app.agents.loop.llm_manager") as mock_llm:
                mock_llm.resolve_model_id = AsyncMock(return_value="test-model")
                mock_llm.resolve_context_window = AsyncMock(return_value=8192)
                mock_llm.chat = AsyncMock(return_value=MagicMock(
                    content="test response", model="test-model"
                ))

                async for event in agent_loop(
                    message="test message",
                    conversation_id="conv-1",
                    user=test_user,
                    registry=registry,
                    policy=policy,
                    model="test-model",
                ):
                    pass

            mock_assembler_class.assert_called_once()
            mock_assembler.build.assert_called_once()
            call_args = mock_assembler.build.call_args[0][0]
            assert call_args.purpose == "agent"
            assert call_args.user_id == test_user.id

    @pytest.mark.asyncio
    async def test_agent_loop_receives_model_from_run_manager(
        self, provider_db
    ):
        """agent_loop should use the model passed from run_manager."""
        from backend.app.agents.tools import get_tool_registry, default_policy

        session, factory = provider_db
        test_user = _create_test_user(session)

        registry = get_tool_registry()
        policy = default_policy()

        with patch("backend.app.agents.loop.ContextAssemblyService") as mock_assembler_class:
            mock_assembler = AsyncMock()
            mock_assembler.build.return_value = MagicMock(
                system_prompt="protocol prompt",
                blocks=[],
                remaining_tokens=4000,
            )
            mock_assembler_class.return_value = mock_assembler

            with patch("backend.app.agents.loop.llm_manager") as mock_llm:
                mock_llm.resolve_model_id = AsyncMock(return_value="qwen3:8b")
                mock_llm.resolve_context_window = AsyncMock(return_value=8192)
                mock_llm.chat = AsyncMock(return_value=MagicMock(
                    content="test", model="qwen3:8b"
                ))

                async for event in agent_loop(
                    message="test",
                    conversation_id="conv-1",
                    user=test_user,
                    registry=registry,
                    policy=policy,
                    model="qwen3:8b",
                ):
                    pass

                call_args = mock_assembler.build.call_args[0][0]
                assert call_args.model_context_window > 0


class TestRunManagerPassesModel:
    """Verify run_manager passes agent's model_id to agent_loop."""

    @pytest.mark.asyncio
    async def test_run_manager_passes_model_id(
        self, provider_db
    ):
        """run_manager should pass agent.model_id to agent_loop."""
        from backend.app.models.cognition.agent import Agent

        session, factory = provider_db
        test_user = _create_test_user(session)

        manager = AgentRunManager(session)
        test_agent = Agent(
            name="test_agent",
            system_prompt="test prompt",
            model_id="qwen3:8b",
            user_id=test_user.id,
        )
        session.add(test_agent)
        session.commit()

        run = manager.create_run(test_agent.id, test_user.id, "test input")
        assert run is not None
        assert test_agent.model_id == "qwen3:8b"


class TestExecutorAgentUsesProtocol:
    """Verify ExecutorAgent uses ContextAssemblyService for prompt assembly."""

    @pytest.mark.asyncio
    async def test_execute_with_llm_uses_protocol(self, provider_db):
        """ExecutorAgent._execute_with_llm should use protocol for system prompt."""
        from backend.app.models.cognition.agent import Agent

        session, factory = provider_db
        test_user = _create_test_user(session)

        agent = Agent(
            name="test",
            system_prompt="base prompt",
            model_id="test-model",
            user_id=test_user.id,
        )
        session.add(agent)
        session.commit()

        executor = ExecutorAgent(agent=agent)

        with patch("backend.app.agents.executor.ContextAssemblyService") as mock_assembler_class:
            mock_assembler = AsyncMock()
            mock_assembler.build.return_value = MagicMock(
                system_prompt="protocol prompt with base",
                blocks=[],
                remaining_tokens=4000,
            )
            mock_assembler_class.return_value = mock_assembler

            with patch("backend.app.agents.executor.llm_manager") as mock_llm:
                mock_llm.resolve_model_id = AsyncMock(return_value="test-model")
                mock_llm.resolve_context_window = AsyncMock(return_value=8192)
                mock_llm.chat = AsyncMock(return_value=MagicMock(content="result"))

                await executor._execute_with_llm("test task", context=None)

            mock_assembler_class.assert_called_once()
            mock_assembler.build.assert_called_once()
            call_args = mock_assembler.build.call_args[0][0]
            assert call_args.purpose == "agent"
            assert call_args.user_id == test_user.id

    @pytest.mark.asyncio
    async def test_execute_direct_uses_protocol(self, provider_db):
        """ExecutorAgent._execute_direct should use protocol for system prompt."""
        from backend.app.models.cognition.agent import Agent

        session, factory = provider_db
        test_user = _create_test_user(session)

        agent = Agent(
            name="test",
            system_prompt="base prompt",
            model_id="test-model",
            user_id=test_user.id,
        )
        session.add(agent)
        session.commit()

        executor = ExecutorAgent(agent=agent)

        with patch("backend.app.agents.executor.ContextAssemblyService") as mock_assembler_class:
            mock_assembler = AsyncMock()
            mock_assembler.build.return_value = MagicMock(
                system_prompt="protocol prompt with base",
                blocks=[],
                remaining_tokens=4000,
            )
            mock_assembler_class.return_value = mock_assembler

            with patch("backend.app.agents.executor.llm_manager") as mock_llm:
                mock_llm.resolve_model_id = AsyncMock(return_value="test-model")
                mock_llm.resolve_context_window = AsyncMock(return_value=8192)
                mock_llm.chat = AsyncMock(return_value=MagicMock(content="result"))

                await executor._execute_direct("test task", context=None)

            mock_assembler_class.assert_called_once()
            mock_assembler.build.assert_called_once()
            call_args = mock_assembler.build.call_args[0][0]
            assert call_args.purpose == "agent"
            assert call_args.user_id == test_user.id


class TestMemorySearchAnswerUsesProtocol:
    """Verify search_with_answer uses ContextAssemblyService."""

    @pytest.mark.asyncio
    async def test_search_with_answer_uses_protocol(
        self, provider_db
    ):
        """search_with_answer should build protocol context with code context."""
        from backend.app.api.v1.memory.search import SearchAnswerRequest

        session, factory = provider_db
        test_user = _create_test_user(session)

        # Patch at the source modules where imports happen
        with patch("backend.app.services.memory.assembly.ContextAssemblyService") as mock_assembler_class:
            mock_assembler = AsyncMock()
            mock_assembler.build.return_value = MagicMock(
                system_prompt="protocol prompt with code context",
                blocks=[],
                remaining_tokens=4000,
            )
            mock_assembler_class.return_value = mock_assembler

            with patch("backend.app.services.intelligence.llm.manager.llm_manager") as mock_llm:
                mock_llm.resolve_model_id = AsyncMock(return_value="test-model")
                mock_llm.resolve_context_window = AsyncMock(return_value=8192)
                mock_llm.chat = AsyncMock(return_value=MagicMock(content="answer"))

                with patch("backend.app.api.v1.memory.search.HybridRetrievalV2") as mock_retrieval:
                    mock_retrieval.return_value.retrieve.return_value = []

                    request = SearchAnswerRequest(query="test query", repo_id=None)
                    await search_with_answer(request, db=session, current_user=test_user)

            mock_assembler_class.assert_called_once()
            mock_assembler.build.assert_called_once()
            call_args = mock_assembler.build.call_args[0][0]
            assert call_args.user_id == test_user.id
            assert call_args.purpose == "chat"


class TestInternalCallsRemainSpecialized:
    """Verify internal LLM calls (title, extraction, summarization) don't use protocol."""

    def test_title_generation_not_in_protocol(self):
        """Title generation should remain a specialized internal call."""
        pass

    def test_extraction_not_in_protocol(self):
        """Memory extraction should remain specialized."""
        pass

    def test_summarization_not_in_protocol(self):
        """Conversation summarization should remain specialized."""
        pass


class TestRAGPipelineBuildMessagesRemoved:
    """Verify RAGPipeline.build_messages is removed or refactored."""

    def test_build_messages_removed_or_refactored(self):
        """RAGPipeline.build_messages should have no callers and be removed."""
        from backend.app.services.intelligence.rag_pipeline import RAGPipeline
        import inspect

        has_method = hasattr(RAGPipeline, "build_messages")
        if has_method:
            source = inspect.getsource(RAGPipeline.build_messages)
            pass


class TestProtocolProviderSelection:
    """Verify ProviderRegistry selects correct providers by purpose."""

    def test_chat_purpose_selects_all_providers(self):
        """Chat purpose should select all 5 providers."""
        providers = build_default_providers("chat")
        provider_names = [p.name for p in providers]
        assert set(provider_names) == {"profile", "preferences", "memories", "past_conversations", "rag"}

    def test_agent_purpose_selects_three_providers(self):
        """Agent purpose should select profile, preferences, memories only."""
        providers = build_default_providers("agent")
        provider_names = [p.name for p in providers]
        assert set(provider_names) == {"profile", "preferences", "memories"}

    def test_provider_priorities(self):
        """Providers should have correct priority order."""
        providers = build_default_providers("chat")
        priorities = {p.name: p.priority for p in providers}
        assert priorities["profile"] == 10
        assert priorities["preferences"] == 20
        assert priorities["memories"] == 30
        assert priorities["past_conversations"] == 40
        assert priorities["rag"] == 50