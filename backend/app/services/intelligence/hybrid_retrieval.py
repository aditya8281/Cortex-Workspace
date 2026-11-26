"""Enhanced hybrid retrieval with multi-collection search, RRF, and MMR."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from backend.app.core.circuit_breaker import qdrant_circuit_breaker
from backend.app.core.config import settings
from backend.app.core.vector_db import VectorDB, get_vector_db
from backend.app.models.awareness.repo_index import RepoIndex
from backend.app.services.intelligence.embedding_service import EmbeddingService, get_embedding_service
from backend.app.services.intelligence.fulltext import FullTextSearch, get_fulltext_search

logger = logging.getLogger(__name__)

CODE_COLLECTION = "cortex_code"
DOCS_COLLECTION = "cortex_docs"
K_RRF = 60  # RRF constant


@dataclass
class RetrievalResult:
    content: str
    source: str  # "vector", "keyword", "graph", "fulltext"
    score: float
    file_path: str = ""
    node_id: int | None = None
    document_id: int | None = None
    chunk_id: int | None = None
    language: str | None = None
    chunk_type: str | None = None
    context: str = ""
    rank: int = 0
    line_start: int | None = None
    line_end: int | None = None
    symbol_name: str | None = None


class HybridRetrievalV2:
    """Enhanced hybrid retrieval with Reciprocal Rank Fusion and MMR diversity."""

    def __init__(
        self,
        db: Session,
        embedding_service: EmbeddingService | None = None,
        vector_db: VectorDB | None = None,
        fulltext_search: FullTextSearch | None = None,
    ):
        self._db = db
        self._embedder = embedding_service or get_embedding_service()
        self._vector_db = vector_db or get_vector_db()
        self._fulltext = fulltext_search or get_fulltext_search(db)

    def retrieve(
        self,
        query: str,
        repo_id: int | None = None,
        limit: int = 10,
        sources: list[str] | None = None,
        diversity_penalty: float = 0.3,
        node_type: str | None = None,
        language: str | None = None,
        user_id: int | None = None,
        content_types: list[str] | None = None,
    ) -> list[RetrievalResult]:
        """Search the user's indexed content.

        *content_types* narrows the search to "code" and/or "documents" so the
        UI can offer real scopes instead of decorative ones.
        """
        if sources is None:
            sources = ["vector", "fulltext"]
        if content_types is None:
            content_types = ["code", "documents"]

        repo_scope = self._repo_scope(repo_id=repo_id, user_id=user_id)
        if repo_scope == []:
            return []

        all_results: dict[str, list[RetrievalResult]] = {}

        if "vector" in sources:
            all_results["vector"] = self._vector_search(
                query,
                repo_scope,
                limit * 3,
                user_id=user_id,
                content_types=content_types,
            )
        if "fulltext" in sources:
            all_results["fulltext"] = self._fulltext_search(
                query,
                repo_scope,
                limit * 3,
                user_id=user_id,
                content_types=content_types,
            )
        if "graph" in sources:
            all_results["graph"] = self._graph_search(query, limit)

        merged = self._rrf_merge(all_results, limit * 3)
        deduped = self._deduplicate_by_file(merged)
        diverse = self._mmr_rerank(deduped, limit, diversity_penalty)
        return diverse

    def _repo_scope(self, repo_id: int | None, user_id: int | None) -> list[int] | None:
        """Resolve repository scope, enforcing ownership for authenticated retrieval."""
        if user_id is None:
            return [repo_id] if repo_id is not None else None

        owned_repo_ids = [
            repo_id
            for (repo_id,) in self._db.query(RepoIndex.id)
            .filter(RepoIndex.user_id == user_id)
            .order_by(RepoIndex.id)
            .all()
        ]
        if repo_id is not None:
            return [repo_id] if repo_id in owned_repo_ids else []
        return owned_repo_ids

    def _vector_search(
        self,
        query: str,
        repo_scope: list[int] | None,
        limit: int,
        user_id: int | None = None,
        content_types: list[str] | None = None,
    ) -> list[RetrievalResult]:
        if not qdrant_circuit_breaker.allow_request():
            logger.warning("Qdrant circuit breaker is OPEN — skipping vector search")
            return []

        # Use the embedding model this user's data was indexed with, so the
        # query vector lives in the same space.
        embedding_model = None
        if user_id is not None:
            from backend.app.services.intelligence.embedding_service import (
                resolve_user_embedding_model,
            )

            embedding_model = resolve_user_embedding_model(self._db, user_id)
        query_vector = self._embedder.embed_single(query, model=embedding_model)
        results = []

        # Authenticated code retrieval must target owned repositories only.
        # ``None`` preserves the legacy unscoped behavior for callers without a user.
        types = content_types or ["code", "documents"]
        # Use tuple[str, dict[str, Any] | None, int | None] for proper scoping
        searches: list[tuple[str, dict[str, Any] | None, int | None]] = []
        if "code" in types:
            code_repo_ids = repo_scope if repo_scope is not None else [None]
            searches.extend(
                (CODE_COLLECTION, {"repo_id": repo_id} if repo_id is not None else None, user_id) for repo_id in code_repo_ids
            )
        if "documents" in types:
            # Documents live in their own collection and are scoped by owner.
            searches.append((DOCS_COLLECTION, {"user_id": user_id} if user_id is not None else None, user_id))

        for collection, filter_payload, search_user_id in searches:
            try:
                # Ensure user_id is included in filter for proper scoping
                fp = filter_payload or {}
                if search_user_id is not None and "user_id" not in fp:
                    fp = {**fp, "user_id": search_user_id}
                hits = self._vector_db.search(
                    collection,
                    query_vector,
                    limit=limit,
                    filter_payload=fp,
                    # Drop weak matches before they enter the candidate pool.
                    # Without a floor, every query returned the same handful of
                    # documents (RRF ranks 1/61, 1/62 …) and the agent cited
                    # them as sources for unrelated questions.
                    score_threshold=settings.RAG_MIN_VECTOR_SCORE,
                )

                for hit in hits:
                    payload = hit.get("payload", {})
                    results.append(
                        RetrievalResult(
                            content=payload.get("content", ""),
                            source="vector",
                            score=hit.get("score", 0.0),
                            file_path=payload.get("file_path", payload.get("path", "")),
                            document_id=payload.get("document_id"),
                            chunk_id=payload.get("chunk_id"),
                            language=payload.get("language"),
                            chunk_type=payload.get("chunk_type"),
                            line_start=payload.get("line_start"),
                            line_end=payload.get("line_end"),
                            symbol_name=payload.get("symbol_name"),
                        )
                    )
                qdrant_circuit_breaker.record_success()
            except Exception as e:
                qdrant_circuit_breaker.record_failure()
                logger.warning("Vector search failed on %s: %s", collection, e)

        return results

    def _fulltext_search(
        self,
        query: str,
        repo_scope: list[int] | None,
        limit: int,
        user_id: int | None = None,
        content_types: list[str] | None = None,
    ) -> list[RetrievalResult]:
        results = []
        types = content_types or ["code", "documents"]

        code_repo_ids = repo_scope if repo_scope is not None else [None]
        for repo_id in code_repo_ids if "code" in types else []:
            code_results = self._fulltext.search_code(
                query,
                repo_id=repo_id,
                limit=limit,
                user_id=user_id,
            )
            for r in code_results:
                results.append(
                    RetrievalResult(
                        content=r.content,
                        source="fulltext",
                        score=min(1.0, r.rank),
                        file_path=r.file_path,
                        chunk_id=r.chunk_id,
                        language=r.language,
                    )
                )

        doc_results = (
            self._fulltext.search_documents(query, limit=limit, user_id=user_id) if "documents" in types else []
        )
        for r in doc_results:
            results.append(
                RetrievalResult(
                    content=r.content,
                    source="fulltext",
                    score=min(1.0, r.rank),
                    document_id=r.document_id,
                )
            )

        return results

    def _graph_search(self, query: str, limit: int) -> list[RetrievalResult]:
        try:
            from backend.app.models.memory.graph import GraphEdge, GraphNode

            terms = query.lower().split()
            results = []

            for term in terms[:3]:
                nodes = self._db.query(GraphNode).filter(GraphNode.name.ilike(f"%{term}%")).limit(5).all()

                for node in nodes:
                    edges = (
                        self._db.query(GraphEdge)
                        .filter((GraphEdge.source_id == node.id) | (GraphEdge.target_id == node.id))
                        .limit(5)
                        .all()
                    )

                    connected_names = set()
                    for edge in edges:
                        other_id = edge.target_id if edge.source_id == node.id else edge.source_id
                        other = self._db.query(GraphNode).filter(GraphNode.id == other_id).first()
                        if other:
                            connected_names.add(other.name)

                    results.append(
                        RetrievalResult(
                            content=f"{node.name} ({node.node_type}): {', '.join(connected_names)}",
                            source="graph",
                            score=0.4,
                            file_path=node.file_path,
                            node_id=node.id,
                        )
                    )

            return results[:limit]
        except Exception as e:
            logger.warning("Graph search failed: %s", e)
            return []

    def _rrf_merge(
        self,
        source_results: dict[str, list[RetrievalResult]],
        limit: int,
    ) -> list[RetrievalResult]:
        doc_scores: dict[str, float] = {}
        doc_results: dict[str, RetrievalResult] = {}
        # Keep the strongest raw relevance per document so the reported score
        # means something. The RRF value alone is only a rank position
        # (1/61, 1/62 …) and looked like "0.016 = 1.6% relevant".
        raw_relevance: dict[str, float] = {}

        for _source_name, results in source_results.items():
            for rank, result in enumerate(results):
                key = self._result_key(result)
                rrf_score = 1.0 / (K_RRF + rank + 1)
                raw_relevance[key] = max(raw_relevance.get(key, 0.0), float(result.score or 0.0))

                if key in doc_scores:
                    doc_scores[key] += rrf_score
                else:
                    doc_scores[key] = rrf_score
                    doc_results[key] = result

        sorted_keys = sorted(doc_scores.keys(), key=lambda k: doc_scores[k], reverse=True)

        merged = []
        top_score = doc_scores[sorted_keys[0]] if sorted_keys else 0.0
        for key in sorted_keys[:limit]:
            result = doc_results[key]
            relevance = raw_relevance.get(key, 0.0)
            if top_score:
                # Rank (relative RRF) x how well the document actually matched.
                result.score = round((doc_scores[key] / top_score) * relevance, 6)
            else:
                result.score = 0.0
            merged.append(result)

        return merged

    def _mmr_rerank(
        self,
        results: list[RetrievalResult],
        limit: int,
        lambda_param: float = 0.3,
    ) -> list[RetrievalResult]:
        if len(results) <= limit:
            return results

        selected = [results[0]]
        remaining = results[1:]

        while len(selected) < limit and remaining:
            best_idx = 0
            best_mmr = -1.0

            for i, candidate in enumerate(remaining):
                relevance = candidate.score
                max_similarity = max(self._text_similarity(candidate.content, s.content) for s in selected)
                mmr = lambda_param * relevance - (1 - lambda_param) * max_similarity

                if mmr > best_mmr:
                    best_mmr = mmr
                    best_idx = i

            selected.append(remaining.pop(best_idx))

        return selected

    @staticmethod
    def _result_key(result: RetrievalResult) -> str:
        if result.document_id:
            return f"doc_{result.document_id}_{result.file_path}"
        if result.file_path:
            line_info = ""
            if result.line_start is not None:
                line_info = f":L{result.line_start}-{result.line_end or result.line_start}"
            return f"file_{result.file_path}{line_info}"
        return f"node_{result.node_id}_{result.content[:50]}"

    @staticmethod
    def _deduplicate_by_file(results: list[RetrievalResult]) -> list[RetrievalResult]:
        seen: dict[str, list[RetrievalResult]] = {}
        for r in results:
            if not r.file_path:
                seen.setdefault("__no_file__", []).append(r)
                continue
            seen.setdefault(r.file_path, []).append(r)

        deduped: list[RetrievalResult] = []
        for file_path, file_results in seen.items():
            if file_path == "__no_file__":
                deduped.extend(file_results)
                continue
            file_results.sort(key=lambda r: r.score, reverse=True)
            keep: list[RetrievalResult] = []
            for r in file_results:
                if r.line_start is None or r.line_end is None:
                    keep.append(r)
                    continue
                overlapping = False
                for k in keep:
                    if k.line_start is None or k.line_end is None:
                        continue
                    if r.line_start <= k.line_end and r.line_end >= k.line_start:
                        overlap_len = min(r.line_end, k.line_end) - max(r.line_start, k.line_start) + 1
                        shorter = min(r.line_end - r.line_start + 1, k.line_end - k.line_start + 1)
                        if overlap_len / max(shorter, 1) > 0.5:
                            overlapping = True
                            break
                if not overlapping:
                    keep.append(r)
            deduped.extend(keep)
        return deduped

    @staticmethod
    def _text_similarity(a: str, b: str) -> float:
        words_a = set(a.lower().split())
        words_b = set(b.lower().split())
        if not words_a or not words_b:
            return 0.0
        intersection = words_a & words_b
        return len(intersection) / max(len(words_a), len(words_b))
