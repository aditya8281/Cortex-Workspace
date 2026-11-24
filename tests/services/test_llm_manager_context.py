"""Model-aware context-window resolution tests."""

from __future__ import annotations

import pytest

from backend.app.core.config import settings
from backend.app.models.intelligence.model_catalog import ModelCatalog
from backend.app.services.intelligence.llm.manager import LLMManager


class _Provider:
    def __init__(self, context_window: int | None = None, model: str | None = None) -> None:
        self._context_window = context_window
        self._model = model
        self.queries: list[str | None] = []

    async def context_window(self, model: str | None = None) -> int | None:
        self.queries.append(model)
        return self._context_window

    async def default_model(self) -> str | None:
        return self._model

    def provider_name(self) -> str:
        return "test"


@pytest.mark.asyncio
async def test_resolver_prefers_the_larger_of_provider_and_catalog(monkeypatch, db_session) -> None:
    db_session.add_all(
        [
            ModelCatalog(
                model_id="qwen3",
                family="qwen3",
                display_name="Qwen3",
                provider="ollama",
                context_length_default=32768,
            ),
            ModelCatalog(
                model_id="qwen3-coder",
                family="qwen3-coder",
                display_name="Qwen3 Coder",
                provider="ollama",
                context_length_default=262144,
            ),
        ]
    )
    db_session.commit()
    provider = _Provider(context_window=4096)
    manager = LLMManager()
    monkeypatch.setattr(manager, "_get_active", _async_value(provider))

    window = await manager.resolve_context_window("qwen3:8b", db=db_session)

    # The provider reports the model's real window; the catalog holds
    # family-level defaults that are often far too small.
    assert window == 32768
    assert provider.queries == ["qwen3:8b"]


@pytest.mark.asyncio
async def test_resolver_uses_exact_catalog_family_metadata(monkeypatch, db_session) -> None:
    db_session.add(
        ModelCatalog(
            model_id="qwen3-8b-instruct",
            family="qwen3",
            display_name="Qwen3 8B Instruct",
            provider="ollama",
            context_length_default=32768,
        )
    )
    db_session.commit()
    provider = _Provider(context_window=4096)
    manager = LLMManager()
    monkeypatch.setattr(manager, "_get_active", _async_value(provider))

    window = await manager.resolve_context_window("qwen3:8b", db=db_session)

    assert window == 32768
    assert provider.queries == ["qwen3:8b"]


@pytest.mark.asyncio
async def test_resolver_uses_running_provider_when_model_is_unknown(monkeypatch) -> None:
    provider = _Provider(context_window=16384)
    manager = LLMManager()
    monkeypatch.setattr(manager, "_get_active", _async_value(provider))

    window = await manager.resolve_context_window(None)

    assert window == 16384
    assert provider.queries == [None]


@pytest.mark.asyncio
async def test_resolver_uses_safe_fallback_when_metadata_is_missing(monkeypatch) -> None:
    provider = _Provider(context_window=None)
    manager = LLMManager()
    monkeypatch.setattr(manager, "_get_active", _async_value(provider))

    window = await manager.resolve_context_window("unknown-model")

    assert window == settings.LLM_CONTEXT_SIZE


def _async_value(value):
    async def _get_active():
        return value

    return _get_active
