"""Vector database abstraction over Qdrant with strict failure mode.

Operations raise exceptions on failure instead of silently returning empty results.
This prevents silent data loss where indexing appears successful but vectors are never stored.
"""

from __future__ import annotations

import logging
import threading
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from qdrant_client import QdrantClient
from qdrant_client.http import models
from qdrant_client.http.models import Distance, FieldCondition, Filter, MatchValue, VectorParams

from backend.app.core.circuit_breaker import qdrant_circuit_breaker
from backend.app.core.config import settings

logger = logging.getLogger(__name__)

VECTOR_SIZE = settings.EMBEDDING_DIM

PointId = int | str | UUID


# Thread-safe singleton lock
_vector_db_lock = threading.Lock()
_vector_db: VectorDB | None = None


def _coerce_point_id(value: object) -> int | UUID:
    """Coerce legacy string IDs to deterministic Qdrant-compatible IDs."""
    if isinstance(value, bool):
        return uuid5(NAMESPACE_URL, str(value))
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError:
            pass
        try:
            parsed = int(value)
        except ValueError:
            return uuid5(NAMESPACE_URL, value)
        return parsed if parsed >= 0 else uuid5(NAMESPACE_URL, value)
    return uuid5(NAMESPACE_URL, str(value))


class VectorDB:
    """Qdrant-based vector database with circuit-breaker protected access.

    Gracefully degrades when Qdrant is unavailable — all operations become
    no-ops and return empty results. Reconnects on first use after recovery.
    """

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        prefer_grpc: bool | None = None,
    ):
        self._host = host or settings.QDRANT_HOST
        self._port = port or settings.QDRANT_PORT
        self._prefer_grpc = prefer_grpc if prefer_grpc is not None else settings.QDRANT_PREFER_GRPC
        self._client: QdrantClient | None = None
        self._available: bool | None = None  # None = not yet checked
        self._connect()

    # ── Connection management ──────────────────────────────────────────────

    def _connect(self) -> bool:
        """Try to connect to Qdrant. Returns True if successful."""
        # Fresh instances may probe once; breaker gates retries of a known-down client.
        if self._available is False and not qdrant_circuit_breaker.allow_request():
            return False

        try:
            self._client = QdrantClient(
                host=self._host,
                port=self._port,
                prefer_grpc=self._prefer_grpc,
                timeout=5,  # Fast fail — don't hang startup
                check_compatibility=False,
            )
            # Probe the connection
            self._client.get_collections()
            self._available = True
            qdrant_circuit_breaker.record_success()
            if self._available is None or not self._available:
                logger.info("Qdrant connection established at %s:%s", self._host, self._port)
            return True
        except Exception as e:
            self._client = None
            self._available = False
            qdrant_circuit_breaker.record_failure()
            logger.warning(
                "Qdrant not available at %s:%s — vector search disabled (%s)",
                self._host,
                self._port,
                e,
            )
            return False

    def _ensure_connected(self) -> bool:
        """Re-check connection if previously unavailable.

        Returns True if Qdrant is available (now or still), False to degrade.
        """
        if self._available:
            return True
        # Try to reconnect (circuit breaker gates this)
        return self._connect()

    @property
    def is_available(self) -> bool:
        """Whether Qdrant is currently reachable."""
        return self._available is True

    # ── Operations ─────────────────────────────────────────────────────────

    def _require_client(self) -> QdrantClient | None:
        """Return client or None — used to narrow type for mypy."""
        if not self._ensure_connected():
            return None
        return self._client

    def upsert(self, collection: str, points: list[dict]) -> bool:
        """Upsert points to Qdrant. Raises on failure.

        Returns:
            True on success.
        Raises:
            RuntimeError: If Qdrant is unavailable or upsert fails.
        """
        client = self._require_client()
        if client is None:
            raise RuntimeError(f"Qdrant unavailable — cannot upsert to '{collection}'")
        try:
            if not client.collection_exists(collection):
                client.create_collection(
                    collection_name=collection,
                    vectors_config=VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE),
                )
            qdrant_points = [
                models.PointStruct(
                    id=_coerce_point_id(p.get("id")),
                    vector=(p["vector"] if isinstance(p.get("vector"), (list, dict)) else []),
                    payload=p.get("payload", {}),
                )
                for p in points
            ]
            client.upsert(collection_name=collection, points=qdrant_points)
            qdrant_circuit_breaker.record_success()
            return True
        except Exception as e:
            logger.error("Qdrant upsert failed: %s", e)
            self._available = False
            qdrant_circuit_breaker.record_failure()
            raise RuntimeError(f"Qdrant upsert failed: {e}") from e

    def search(
        self,
        collection: str,
        query: list[float],
        limit: int = 10,
        filter_payload: dict | None = None,
        exclude_payload: dict | None = None,
        score_threshold: float | None = None,
    ) -> list[dict]:
        """Search Qdrant for similar vectors. Raises on failure.

        Returns:
            List of search results.
        Raises:
            RuntimeError: If Qdrant is unavailable or search fails.
        """
        client = self._require_client()
        if client is None:
            raise RuntimeError(f"Qdrant unavailable — cannot search '{collection}'")

        try:
            if not client.collection_exists(collection):
                return []

            must_conditions: list[Any] = []
            must_not_conditions: list[Any] = []
            if filter_payload:
                must_conditions = [
                    FieldCondition(key=key, match=MatchValue(value=value)) for key, value in filter_payload.items()
                ]
            if exclude_payload:
                must_not_conditions = [
                    FieldCondition(
                        key=key,
                        match=MatchValue(value=value),
                    )
                    for key, value in exclude_payload.items()
                ]
            query_filter = None
            if must_conditions or must_not_conditions:
                query_filter = Filter(
                    must=must_conditions,
                    must_not=must_not_conditions,
                )

            result = client.query_points(
                collection_name=collection,
                query=query,
                limit=limit,
                query_filter=query_filter,
                score_threshold=score_threshold,
            )
            qdrant_circuit_breaker.record_success()
            return [{"id": p.id, "score": p.score, "payload": p.payload or {}} for p in result.points]
        except Exception as e:
            logger.error("Qdrant search failed: %s", e)
            self._available = False
            qdrant_circuit_breaker.record_failure()
            raise RuntimeError(f"Qdrant search failed: {e}") from e

    def delete(self, collection: str, point_ids: list[str]) -> None:
        """Delete points from Qdrant. Raises on failure.

        Raises:
            RuntimeError: If Qdrant is unavailable or delete fails.
        """
        client = self._require_client()
        if client is None:
            raise RuntimeError(f"Qdrant unavailable — cannot delete from '{collection}'")
        try:
            if client.collection_exists(collection):
                client.delete(
                    collection_name=collection,
                    points_selector=models.PointIdsList(points=[_coerce_point_id(point_id) for point_id in point_ids]),
                )
            qdrant_circuit_breaker.record_success()
        except Exception as e:
            logger.error("Qdrant delete failed: %s", e)
            self._available = False
            qdrant_circuit_breaker.record_failure()
            raise RuntimeError(f"Qdrant delete failed: {e}") from e

    def list_collections(self) -> list[str]:
        """List Qdrant collections. Raises on failure.

        Returns:
            List of collection names.
        Raises:
            RuntimeError: If Qdrant is unavailable.
        """
        client = self._require_client()
        if client is None:
            raise RuntimeError("Qdrant unavailable — cannot list collections")
        try:
            cols = [c.name for c in client.get_collections().collections]
            qdrant_circuit_breaker.record_success()
            return cols
        except Exception as e:
            logger.error("Qdrant list_collections failed: %s", e)
            self._available = False
            qdrant_circuit_breaker.record_failure()
            raise RuntimeError(f"Qdrant list_collections failed: {e}") from e


def get_vector_db() -> VectorDB:
    """Get or create the global VectorDB singleton (thread-safe)."""
    global _vector_db
    if _vector_db is None:
        with _vector_db_lock:
            if _vector_db is None:
                _vector_db = VectorDB()
    return _vector_db
