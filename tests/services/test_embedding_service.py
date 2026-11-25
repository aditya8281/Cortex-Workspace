"""Unit tests for EmbeddingService (mock fallback for testing)."""

import pytest

from backend.app.services.intelligence.embedding_service import EMBEDDING_DIM, EmbeddingService


@pytest.fixture(name="svc")
def fixture_svc() -> EmbeddingService:
    return EmbeddingService()


class TestEmbeddingService:
    def test_init(self, svc: EmbeddingService) -> None:
        assert svc.model_path is None or svc.model_path == ""
        assert svc._model is None
        assert svc._tokenizer is None

    def test_embed_single_with_fallback(self, svc: EmbeddingService) -> None:
        vec = svc.embed_with_fallback("hello world")
        assert isinstance(vec, list)
        assert len(vec) == EMBEDDING_DIM
        assert all(isinstance(v, float) for v in vec)

    def test_embed_batch_with_fallback(self, svc: EmbeddingService) -> None:
        results = svc.embed_batch_with_fallback(["hello", "world", "foo bar"])
        assert len(results) == 3
        for vec in results:
            assert len(vec) == EMBEDDING_DIM
            assert all(isinstance(v, float) for v in vec)

    def test_embed_empty_string(self, svc: EmbeddingService) -> None:
        vec = svc.embed_with_fallback("")
        assert isinstance(vec, list)
        assert len(vec) == EMBEDDING_DIM
        assert all(isinstance(v, float) for v in vec)

    def test_model_dimension(self, svc: EmbeddingService) -> None:
        vec = svc.embed_with_fallback("verify dimension")
        assert len(vec) == 768

    def test_mock_fallback(self, svc: EmbeddingService) -> None:
        vec = svc.embed_with_fallback("mock test")
        assert svc._model is None
        assert len(vec) == EMBEDDING_DIM

    def test_embed_reproducible(self, svc: EmbeddingService) -> None:
        v1 = svc.embed_with_fallback("deterministic")
        v2 = svc.embed_with_fallback("deterministic")
        assert v1 == v2

    def test_embed_different_texts_different_vectors(self, svc: EmbeddingService) -> None:
        v1 = svc.embed_with_fallback("cat")
        v2 = svc.embed_with_fallback("dog")
        assert v1 != v2

    def test_embed_batch_single(self, svc: EmbeddingService) -> None:
        results = svc.embed_batch_with_fallback(["only one"])
        assert len(results) == 1
        assert len(results[0]) == EMBEDDING_DIM

    def test_embed_batch_empty(self, svc: EmbeddingService) -> None:
        results = svc.embed_batch_with_fallback([])
        assert results == []

    def test_embed_normalized(self, svc: EmbeddingService) -> None:
        vec = svc.embed_with_fallback("check norm")
        norm = sum(v * v for v in vec) ** 0.5
        assert abs(norm - 1.0) < 1e-6

    def test_without_default_model_loads_nothing(self) -> None:
        svc = EmbeddingService()
        assert svc is not None
        assert svc._model is None

    def test_embed_call_twice(self, svc: EmbeddingService) -> None:
        svc.embed_with_fallback("first")
        svc.embed_with_fallback("second")
        assert svc._model is None

    def test_embed_strict_raises_without_backend(self, svc: EmbeddingService) -> None:
        """embed() and embed_strict() should raise when no real backend available.

        Note: If Ollama is running locally, this test will pass because a real
        backend IS available. The test verifies the error message is correct
        when no backend is available.
        """
        # Force mock backend by making _load_model think no backend is available
        svc._backend = "mock"
        svc._model = None
        svc._tokenizer = None

        with pytest.raises(RuntimeError, match="No real embedding backend available"):
            svc.embed("test")
        with pytest.raises(RuntimeError, match="No real embedding backend available"):
            svc.embed_strict("test")
        with pytest.raises(RuntimeError, match="No real embedding backend available"):
            svc.embed_single("test")
        with pytest.raises(RuntimeError, match="No real embedding backend available"):
            svc.embed_batch(["test"])

