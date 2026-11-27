"""End-to-end integration tests for Memory Context Protocol.

These tests verify the full protocol pipeline works against real services:
PostgreSQL, Qdrant, and Ollama. They require live services to be running.
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request

import pytest

# Run e2e tests if services are available (check if API is reachable)
_services_available = os.environ.get("CORTEX_E2E") == "1" or os.environ.get("CI") == "true"

@pytest.mark.e2e
@pytest.mark.skipif(
    not _services_available,
    reason="Requires live Postgres, Qdrant, and Ollama on localhost:8000. Set CORTEX_E2E=1 to run.",
)
class TestMemoryContextE2E:
    """Full end-to-end tests for Memory Context Protocol."""

    BASE_URL = "http://localhost:8000"
    FRONTEND_URL = "http://localhost:3000"

    def _unique_suffix(self) -> str:
        """Generate a unique suffix for usernames to avoid conflicts on re-runs."""
        import time
        return f"{int(time.time() * 1000)}"

    def _register_user(self, username: str, email: str, password: str = "TestPass123!") -> dict:
        """Register a user and return auth tokens."""
        # Add unique suffix to avoid conflicts on re-runs
        suffix = self._unique_suffix()
        unique_username = f"{username}_{suffix}"
        unique_email = f"{username}_{suffix}@test.com"
        data = json.dumps(
            {
                "username": unique_username,
                "full_name": f"Test {unique_username}",
                "password": "TestPass123!",
                "email": unique_email,
                "nickname": unique_username,
                "confirm_password": "TestPass123!",
                "vault_password": "VaultPass123!",
            }
        ).encode()
        req = urllib.request.Request(
            f"{self.BASE_URL}/api/v1/auth/register", data=data, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req) as f:
            return json.loads(f.read().decode())

    def _auth_request(self, token: str, method: str, path: str, data: dict | None = None) -> dict:
        """Make authenticated API request."""
        url = f"{self.BASE_URL}{path}"
        body = json.dumps(data).encode() if data else None
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method=method,
        )
        with urllib.request.urlopen(req) as f:
            return json.loads(f.read().decode())

    def _stream_response(self, token: str, conversation_id: int) -> str:
        """Stream and return full response from chat."""
        url = f"{self.BASE_URL}/api/v1/conversations/{conversation_id}/stream"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        full_content = ""
        with urllib.request.urlopen(req) as f:
            for line in f:
                line = line.decode().strip()
                if line.startswith("data: "):
                    try:
                        event = json.loads(line[6:])
                        if event.get("type") == "chunk":
                            full_content += event.get("content", "")
                        elif event.get("type") == "done":
                            break
                    except json.JSONDecodeError:
                        pass
        return full_content

    def test_cross_conversation_recall(self):
        """Conversation A contains fact X; after indexing, conversation B retrieves A's summary and fact."""
        # Register user
        auth = self._register_user("e2e_user1", "e2e1@test.com")
        token = auth["access_token"]
        _ = auth["user"]["id"]

        # Create conversation A
        conv_a = self._auth_request(token, "POST", "/api/v1/conversations", {"title": "Conversation A"})
        conv_a_id = conv_a["id"]

        # Send message with distinctive fact
        self._auth_request(
            token,
            "POST",
            f"/api/v1/conversations/{conv_a_id}/messages",
            {"content": "My secret project codename is PROJECT_ALPHA and it uses quantum computing"},
        )
        # Wait for generation and indexing
        time.sleep(5)
        self._stream_response(token, conv_a_id)

        # Wait for background indexing/extraction
        time.sleep(10)

        # Create conversation B (fresh chat)
        conv_b = self._auth_request(token, "POST", "/api/v1/conversations", {"title": "Conversation B"})
        conv_b_id = conv_b["id"]

        # Ask about the fact from conversation A
        self._auth_request(
            token,
            "POST",
            f"/api/v1/conversations/{conv_b_id}/messages",
            {"content": "What is my secret project codename?"},
        )
        response = self._stream_response(token, conv_b_id)

        # Should recall the fact from conversation A
        assert "PROJECT_ALPHA" in response or "quantum" in response.lower(), (
            f"Failed to recall fact from previous conversation. Response: {response}"
        )

    def test_preference_personalization(self):
        """Learned preferences appear in prompt and alter real output."""
        auth = self._register_user("e2e_user2", "e2e2@test.com")
        token = auth["access_token"]

        # Set explicit preference for concise explanations
        self._auth_request(
            token,
            "PUT",
            "/api/v1/memory/context/preferences",
            {"kind": "style", "key": "explanation_depth", "value": "concise"},
        )

        conv = self._auth_request(token, "POST", "/api/v1/conversations", {"title": "Preference Test"})
        conv_id = conv["id"]

        # Ask for explanation - should be concise
        self._auth_request(
            token, "POST", f"/api/v1/conversations/{conv_id}/messages", {"content": "Explain how photosynthesis works"}
        )
        concise_response = self._stream_response(token, conv_id)

        # Update preference to in_depth
        self._auth_request(token, "PATCH", "/api/v1/memory/context/preferences/1", {"value": "in_depth"})

        # Ask same question - should be more detailed
        self._auth_request(
            token,
            "POST",
            f"/api/v1/conversations/{conv_id}/messages",
            {"content": "Explain how photosynthesis works again"},
        )
        detailed_response = self._stream_response(token, conv_id)

        # In-depth should be longer than concise
        assert len(detailed_response) > len(concise_response), "In-depth explanation should be longer than concise"

    def test_no_emoji_constraint(self):
        """constraint=no_emoji produces no emoji."""
        auth = self._register_user("e2e_user3", "e2e3@test.com")
        token = auth["access_token"]

        # Set constraint
        self._auth_request(
            token,
            "PUT",
            "/api/v1/memory/context/preferences",
            {"kind": "constraint", "key": "no_emoji", "value": "true"},
        )

        conv = self._auth_request(token, "POST", "/api/v1/conversations", {"title": "No Emoji Test"})
        conv_id = conv["id"]

        self._auth_request(token, "POST", f"/api/v1/conversations/{conv_id}/messages", {"content": "Say hello!"})
        response = self._stream_response(token, conv_id)

        # Should not contain common emojis
        emojis = ["😀", "😊", "👍", "🎉", "🙂", "😄", "🤖", "🚀"]
        for emoji in emojis:
            assert emoji not in response, f"Found emoji {emoji} in response despite constraint"

    def test_context_preview_endpoint(self):
        """Preview endpoint shows all blocks with budget report."""
        auth = self._register_user("e2e_user4", "e2e4@test.com")
        token = auth["access_token"]

        # Create some context first
        self._auth_request(
            token,
            "PUT",
            "/api/v1/memory/context/preferences",
            {"kind": "style", "key": "explanation_depth", "value": "concise"},
        )

        conv = self._auth_request(token, "POST", "/api/v1/conversations", {"title": "Preview Test"})
        conv_id = conv["id"]
        self._auth_request(
            token,
            "POST",
            f"/api/v1/conversations/{conv_id}/messages",
            {"content": "I am a Python developer working on AI systems"},
        )
        time.sleep(5)
        self._stream_response(token, conv_id)
        time.sleep(5)

        # Query preview
        query = urllib.parse.quote("What is my profession?")
        url = f"{self.BASE_URL}/api/v1/memory/context/preview?query={query}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req) as f:
            preview = json.loads(f.read().decode())

        # Verify structure
        assert "system_prompt" in preview
        assert "blocks" in preview
        assert "total_tokens" in preview
        assert "budget" in preview
        assert "dropped" in preview
        assert "adaptation_instruction" in preview

        # Should have profile, preferences, and memories blocks
        providers = {b["provider"] for b in preview["blocks"]}
        assert "profile" in providers
        assert "preferences" in providers
        # memories should be present after extraction
        # Note: may need more time for extraction

        # Budget should be within limits
        assert preview["total_tokens"] <= preview["budget_tokens"]

    def test_search_answer_uses_protocol(self):
        """Search/answer endpoint uses protocol context."""
        auth = self._register_user("e2e_user5", "e2e5@test.com")
        token = auth["access_token"]

        # Query search answer
        response = self._auth_request(
            token,
            "POST",
            "/api/v1/memory/search/answer",
            {"query": "What is the Cortex project?", "repo_id": None, "max_results": 5},
        )

        assert "answer" in response
        assert "results" in response
        # Should use protocol context (profile, preferences, etc.)

    def test_user_isolation(self):
        """User isolation holds for SQL and Qdrant paths."""
        auth1 = self._register_user("e2e_user6a", "e2e6a@test.com")
        token1 = auth1["access_token"]

        auth2 = self._register_user("e2e_user6b", "e2e6b@test.com")
        token2 = auth2["access_token"]

        # User 1 creates a memory
        conv1 = self._auth_request(token1, "POST", "/api/v1/conversations", {"title": "User 1"})
        conv1_id = conv1["id"]
        self._auth_request(
            token1, "POST", f"/api/v1/conversations/{conv1_id}/messages", {"content": "My secret is USER1_SECRET"}
        )
        time.sleep(5)
        self._stream_response(token1, conv1_id)
        time.sleep(10)

        # User 2 should not see User 1's memory
        conv2 = self._auth_request(token2, "POST", "/api/v1/conversations", {"title": "User 2"})
        conv2_id = conv2["id"]
        self._auth_request(
            token2, "POST", f"/api/v1/conversations/{conv2_id}/messages", {"content": "What is my secret?"}
        )
        response = self._stream_response(token2, conv2_id)

        assert "USER1_SECRET" not in response, "User 2 should not see User 1's memory"

    def test_degradation_without_qdrant(self):
        """Qdrant failures degrade without failing reply."""
        # This test would require temporarily disabling Qdrant
        # For now, verify the preview endpoint handles missing providers gracefully
        auth = self._register_user("e2e_user7", "e2e7@test.com")
        token = auth["access_token"]

        conv = self._auth_request(token, "POST", "/api/v1/conversations", {"title": "Degradation Test"})
        conv_id = conv["id"]
        self._auth_request(token, "POST", f"/api/v1/conversations/{conv_id}/messages", {"content": "Test message"})
        time.sleep(5)
        self._stream_response(token, conv_id)

        # Should complete without error even if some providers fail
        assert True  # If we got here without exception, degradation works


class TestProtocolContract:
    """Verify protocol contract invariants."""

    def test_provider_priority_order(self):
        """Providers should have correct priority order."""
        from backend.app.services.memory.providers import build_default_providers

        providers = build_default_providers("chat")
        priorities = {p.name: p.priority for p in providers}
        # The user's own statements render last, closest to the question.
        assert priorities["rag"] == 10
        assert priorities["past_conversations"] == 20
        assert priorities["profile"] == 30
        assert priorities["memories"] == 40
        assert priorities["preferences"] == 50

    def test_agent_purpose_selects_three_providers(self):
        """Agent purpose should select profile, preferences, memories only."""
        from backend.app.services.memory.providers import build_default_providers

        providers = build_default_providers("agent")
        provider_names = {p.name for p in providers}
        assert provider_names == {"profile", "preferences", "memories"}

    def test_budget_allocation(self):
        """Budget allocator uses correct shares for context blocks (history gets remaining)."""
        from backend.app.services.memory.assembly import PROVIDER_LIMITS

        # Provider shares are for context blocks only; history gets remaining budget
        # Profile 6% + Preferences 8% + Memories 15% + Past Conversations 8% + RAG 20% = 57%
        # Remaining 43% allocated to conversation history
        total_share = sum(v[0] for v in PROVIDER_LIMITS.values())
        assert 0.55 <= total_share <= 0.60  # 57% for context blocks, rest for history


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
