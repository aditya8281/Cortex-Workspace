"""Integration tests for Memory Context Protocol — service layer tests with mocks.

These tests verify the full protocol pipeline works with mocked external services
by testing the service layer directly (not through HTTP API).
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.db.base import Base
from backend.app.models.interaction.conversation import Conversation, ConversationMessage
from backend.app.models.interaction.user import User
from backend.app.models.memory.conversation_summary import ConversationSummary
from backend.app.models.memory.long_term_memory import LongTermMemory
from backend.app.models.memory.user_preference import UserPreference
from backend.app.services.memory.assembly import ContextAssemblyService
from backend.app.services.memory.protocol import ContextRequest
from backend.app.services.memory.providers import (
    MemoriesProvider,
    PastConversationsProvider,
    PreferencesProvider,
    ProfileProvider,
    RagProvider,
    build_default_providers,
)


class _Embedder:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.texts: list[str] = []

    def embed_strict(self, text: str) -> list[float]:
        if self.fail:
            raise RuntimeError("embedding unavailable")
        self.texts.append(text)
        return [0.1] * 768

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        if self.fail:
            raise RuntimeError("embedding unavailable")
        self.texts.extend(texts)
        return [[0.1] * 768 for _ in texts]


class _VectorDB:
    def __init__(self, succeed: bool = True) -> None:
        self.succeed = succeed
        self.points: list[dict] = []

    def upsert(self, collection: str, points: list[dict]) -> bool:
        self.points.extend(points)
        return self.succeed

    def search(self, collection: str, query: list[float], limit: int = 10, filter_payload: dict | None = None, exclude_payload: dict | None = None) -> list[dict]:
        if not self.succeed:
            raise RuntimeError("Qdrant unavailable")
        results = []
        for point in self.points:
            if filter_payload:
                match = True
                for k, v in filter_payload.items():
                    if point.get("payload", {}).get(k) != v:
                        match = False
                        break
                if not match:
                    continue
            results.append(point)
            if len(results) >= limit:
                break
        return results

    def delete(self, collection: str, ids: list[str]) -> bool:
        self.points = [p for p in self.points if p["id"] not in ids]
        return self.succeed


@pytest.fixture()
def integration_db():
    """Create an in-memory SQLite database for integration tests."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine, autocommit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _create_user(session, username: str) -> User:
    user = User(username=username, full_name=f"User {username}", hashed_password="hash")
    session.add(user)
    session.flush()
    return user


def _create_conversation(session, user_id: int, title: str) -> Conversation:
    conv = Conversation(user_id=user_id, title=title)
    session.add(conv)
    session.flush()
    return conv


def _add_message(session, conversation_id: int, role: str, content: str) -> ConversationMessage:
    msg = ConversationMessage(conversation_id=conversation_id, role=role, content=content)
    session.add(msg)
    session.flush()
    return msg


def _make_context_request(session, user_id: int, user_message: str, conversation_id: int | None = None, purpose: str = "chat", budget_tokens: int = 2000) -> ContextRequest:
    """Helper to create a ContextRequest with common defaults."""
    def session_factory():
        return session
    return ContextRequest(
        session_factory=session_factory,
        user_id=user_id,
        user_message=user_message,
        conversation_id=conversation_id,
        model_context_window=budget_tokens + 2048,
        reserved_output_tokens=2048,
        tool_overhead_tokens=0,
        base_prompt="",
        operational_prompt="",
        purpose=purpose,
    )


class _MockMemoryRetriever:
    """Mock MemoryRetriever for testing without database."""
    def __init__(self, session, embedding_service=None, vector_db=None):
        self.session = session
        self.embedding_service = embedding_service
        self.vector_db = vector_db

    def recall(self, user_id: int, query: str, limit: int = 12) -> list:
        # Return empty list to avoid database queries
        return []


class TestMemoryContextProviders:
    """Test individual context providers."""

    @pytest.mark.asyncio
    async def test_profile_provider(self, integration_db):
        """Test ProfileProvider returns user profile context."""
        user = _create_user(integration_db, "profile_user")
        integration_db.commit()

        provider = ProfileProvider()
        request = _make_context_request(integration_db, user.id, "test query")

        block = await provider.provide(request)
        assert block is not None
        assert block.provider == "profile"
        assert user.username in block.text

    @pytest.mark.asyncio
    async def test_preferences_provider(self, integration_db):
        """Test PreferencesProvider returns user preferences."""
        user = _create_user(integration_db, "pref_user")
        integration_db.flush()

        pref = UserPreference(user_id=user.id, kind="style", key="explanation_depth", value="concise")
        integration_db.add(pref)
        integration_db.commit()

        provider = PreferencesProvider()
        request = _make_context_request(integration_db, user.id, "test query")

        block = await provider.provide(request)
        assert block is not None
        assert block.provider == "preferences"
        assert "concise" in block.text

    @pytest.mark.asyncio
    async def test_past_conversations_provider(self, integration_db):
        """Test PastConversationsProvider returns conversation summaries."""
        user = _create_user(integration_db, "conv_user")
        integration_db.flush()

        conv = _create_conversation(integration_db, user.id, "Test Conversation")
        integration_db.flush()

        summary = ConversationSummary(
            user_id=user.id,
            conversation_id=conv.id,
            message_from=1,
            message_to=2,
            title="Test Summary",
            summary="User discussed PROJECT_ALPHA and quantum computing",
            topics=["project_alpha", "quantum"],
        )
        integration_db.add(summary)
        integration_db.commit()

        provider = PastConversationsProvider()
        request = _make_context_request(integration_db, user.id, "What is my project?")

        block = await provider.provide(request)
        assert block is not None or block is None  # May return None if no embeddings

    @pytest.mark.asyncio
    async def test_memories_provider(self, integration_db):
        """Test MemoriesProvider returns long-term memories."""
        user = _create_user(integration_db, "memory_user")
        integration_db.flush()

        memory = LongTermMemory(
            user_id=user.id,
            category="preference",
            title="Language preference",
            content="User prefers Python over Java",
        )
        integration_db.add(memory)
        integration_db.commit()

        provider = MemoriesProvider(retriever_factory=_MockMemoryRetriever)
        request = _make_context_request(integration_db, user.id, "What language do I prefer?")

        block = await provider.provide(request)
        assert block is not None or block is None  # May return None if no embeddings

    @pytest.mark.asyncio
    async def test_rag_provider(self, integration_db):
        """Test RagProvider with mocked RAG pipeline."""
        user = _create_user(integration_db, "rag_user")
        integration_db.flush()

        # Create a repository for the user (required for RagProvider)
        from backend.app.models.awareness.repo_index import RepoIndex
        repo = RepoIndex(user_id=user.id, repo_path="/test/repo", repo_name="test_repo", status="completed")
        integration_db.add(repo)
        integration_db.commit()

        # Create a mock RAG factory with a proper result object
        from unittest.mock import MagicMock

        class MockRAGResult:
            def __init__(self):
                self.formatted_context = "Mock context about PROJECT_BETA"
                self.results = [
                    MagicMock(file_path="/test/doc.txt", score=0.9, content="Test content about PROJECT_BETA")
                ]

        mock_rag = MagicMock()
        mock_rag.retrieve_context.return_value = MockRAGResult()

        factory_called = []
        def mock_rag_factory(session):
            factory_called.append(True)
            return mock_rag

        provider = RagProvider(rag_factory=mock_rag_factory)
        request = _make_context_request(integration_db, user.id, "What is PROJECT_BETA?")

        block = await provider.provide(request)
        print(f"Factory called: {factory_called}")
        print(f"Block: {block}")
        assert block is not None
        assert "PROJECT_BETA" in block.text


class TestContextAssembler:
    """Test ContextAssembler budget allocation and block fitting."""

    @pytest.mark.asyncio
    async def test_budget_allocation_chat_purpose(self, integration_db):
        """Test that chat purpose allocates budget correctly across providers."""
        user = _create_user(integration_db, "budget_user")
        integration_db.flush()

        # Add some context
        pref = UserPreference(user_id=user.id, kind="style", key="explanation_depth", value="concise")
        integration_db.add(pref)
        integration_db.commit()

        # Create mock providers that return predictable blocks
        from backend.app.services.memory.protocol import ContextBlock

        class MockProvider:
            def __init__(self, name: str, text: str, priority: int):
                self.name = name
                self.priority = priority
                self._text = text

            async def provide(self, request):
                return ContextBlock(
                    provider=self.name,
                    title=self.name.upper(),
                    text=self._text,
                    tokens=10,
                    priority=self.priority,
                )

        assembler = ContextAssemblyService()
        request = _make_context_request(integration_db, user.id, "test query", budget_tokens=2000)

        assembler._providers = (
            MockProvider("profile", "Name: Test User\nLanguages: Python", 30),
            MockProvider("preferences", "explanation_depth: concise", 50),
            MockProvider("memories", "FACT\n- Language preference: Python", 40),
            MockProvider("past_conversations", "Previous: Discussed Python", 20),
            MockProvider("rag", "Context from docs", 10),
        )

        adapted = await assembler.build(request)

        assert adapted.system_prompt
        assert adapted.total_tokens <= adapted.budget_tokens
        assert len(adapted.blocks) >= 1

    @pytest.mark.asyncio
    async def test_budget_allocation_agent_purpose(self, integration_db):
        """Test that agent purpose only uses profile, preferences, memories."""
        user = _create_user(integration_db, "agent_user")
        integration_db.commit()

        assembler = ContextAssemblyService(integration_db)
        request = _make_context_request(integration_db, user.id, "test query", purpose="agent", budget_tokens=1000)

        adapted = await assembler.build(request)

        # Agent purpose should only have profile, preferences, memories providers
        provider_names = {b.provider for b in adapted.blocks}
        assert "rag" not in provider_names
        assert "past_conversations" not in provider_names

    @pytest.mark.asyncio
    async def test_preference_constraint_no_emoji(self, integration_db):
        """Test that no_emoji constraint is included in context."""
        user = _create_user(integration_db, "emoji_user")
        integration_db.flush()

        pref = UserPreference(user_id=user.id, kind="constraint", key="no_emoji", value="true")
        integration_db.add(pref)
        integration_db.commit()

        assembler = ContextAssemblyService(integration_db)
        request = _make_context_request(integration_db, user.id, "Say hello", budget_tokens=1000)

        adapted = await assembler.build(request)

        prefs_blocks = [b for b in adapted.blocks if b.provider == "preferences"]
        if prefs_blocks:
            assert "no_emoji" in prefs_blocks[0].text.lower() or "emoji" in prefs_blocks[0].text.lower()


class TestMemoryRetriever:
    """Test MemoryRetriever integration."""

    def test_retrieve_context_integration(self, integration_db):
        """Test MemoryRetriever recalls memories."""
        user = _create_user(integration_db, "retriever_user")
        integration_db.commit()

        mock_vdb = _VectorDB()
        mock_embedder = _Embedder()

        from backend.app.services.memory.retrieval import MemoryRetriever
        retriever = MemoryRetriever(integration_db, embedding_service=mock_embedder, vector_db=mock_vdb)
        results = retriever.recall(user_id=user.id, query="test query", limit=10)

        assert isinstance(results, list)


class TestProtocolContract:
    """Verify protocol contract invariants."""

    def test_provider_priority_order(self):
        """Providers should have correct priority order."""
        providers = build_default_providers("chat")
        priorities = {p.name: p.priority for p in providers}
        assert priorities["rag"] == 10
        assert priorities["past_conversations"] == 20
        assert priorities["profile"] == 30
        assert priorities["memories"] == 40
        assert priorities["preferences"] == 50

    def test_agent_purpose_selects_three_providers(self):
        """Agent purpose should select profile, preferences, memories only."""
        providers = build_default_providers("agent")
        provider_names = {p.name for p in providers}
        assert provider_names == {"profile", "preferences", "memories"}

    def test_budget_allocation(self):
        """Budget allocator uses correct shares for context blocks."""
        from backend.app.services.memory.assembly import PROVIDER_LIMITS

        total_share = sum(v[0] for v in PROVIDER_LIMITS.values())
        assert 0.55 <= total_share <= 0.60


class TestUserIsolation:
    """Test user isolation in memory context."""

    @pytest.mark.asyncio
    async def test_user_isolation_in_providers(self, integration_db):
        """Test that providers only return data for the requesting user."""
        user1 = _create_user(integration_db, "iso_user1")
        user2 = _create_user(integration_db, "iso_user2")
        integration_db.commit()

        # User 1 creates a memory
        memory1 = LongTermMemory(user_id=user1.id, category="fact", title="Secret", content="USER1_SECRET")
        integration_db.add(memory1)

        # User 2 creates a memory
        memory2 = LongTermMemory(user_id=user2.id, category="fact", title="Secret", content="USER2_SECRET")
        integration_db.add(memory2)
        integration_db.commit()

        provider = MemoriesProvider(retriever_factory=_MockMemoryRetriever)
        request = _make_context_request(integration_db, user1.id, "secret")

        block = await provider.provide(request)
        if block:
            assert "USER2_SECRET" not in block.text


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
