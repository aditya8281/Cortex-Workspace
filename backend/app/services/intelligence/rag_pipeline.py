"""RAG Conversation Pipeline — retrieves context before LLM calls."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy.orm import Session

from backend.app.services.intelligence.hybrid_retrieval import HybridRetrievalV2, RetrievalResult
from backend.app.services.interaction.conversation import ConversationService, estimate_tokens

logger = logging.getLogger(__name__)

MAX_CONTEXT_TOKENS = 4000
MAX_CONTEXT_RESULTS = 8


@dataclass
class RAGContext:
    results: list[RetrievalResult]
    formatted_context: str
    total_tokens: int
    source_count: int


class RAGPipeline:
    """Retrieves relevant knowledge and injects it into conversation context."""

    def __init__(
        self,
        db: Session,
        retrieval: HybridRetrievalV2 | None = None,
        conversation_service: ConversationService | None = None,
    ):
        self._db = db
        self._retrieval = retrieval or HybridRetrievalV2(db)
        self._conv_service = conversation_service or ConversationService(db)  # RAG only reads, dual-write optional

    def retrieve_context(
        self,
        query: str,
        repo_id: int | None = None,
        max_tokens: int = MAX_CONTEXT_TOKENS,
        max_results: int = MAX_CONTEXT_RESULTS,
        user_id: int | None = None,
        repo_ids: list[int] | None = None,
    ) -> RAGContext:
        if repo_ids is None:
            results = self._retrieval.retrieve(
                query=query,
                repo_id=repo_id,
                limit=max_results,
                sources=["vector", "fulltext"],
                user_id=user_id,
            )
        else:
            results = []
            for scoped_repo_id in repo_ids:
                results.extend(
                    self._retrieval.retrieve(
                        query=query,
                        repo_id=scoped_repo_id,
                        limit=max_results,
                        sources=["vector", "fulltext"],
                        user_id=user_id,
                    )
                )
            results = sorted(results, key=lambda result: result.score, reverse=True)[:max_results]

        formatted_parts = []
        total_tokens = 0
        source_count = 0

        for i, result in enumerate(results):
            ref = f"[{i + 1}] "
            if result.file_path:
                ref += result.file_path
                if result.line_start is not None:
                    ref += f":L{result.line_start}-{result.line_end or result.line_start}"
            else:
                ref += "knowledge"
            if result.language:
                ref += f" ({result.language})"
            ref += f"\n{result.content[:500]}"

            ref_tokens = estimate_tokens(ref)
            if total_tokens + ref_tokens > max_tokens:
                break

            formatted_parts.append(ref)
            total_tokens += ref_tokens
            source_count += 1

        formatted_context = "\n\n---\n\n".join(formatted_parts) if formatted_parts else ""

        return RAGContext(
            results=results[:source_count],
            formatted_context=formatted_context,
            total_tokens=total_tokens,
            source_count=source_count,
        )

    def consolidate(
        self,
        conversation_id: int,
        user_id: int | None = None,
    ) -> list[str]:
        messages = self._conv_service.get_messages(
            conversation_id,
            limit=20,
            user_id=user_id,
        )
        if len(messages) < 4:
            return []

        facts = []
        for i in range(0, len(messages) - 1, 2):
            if messages[i].role == "user" and messages[i + 1].role == "assistant":  # type: ignore[index]
                user_content = messages[i].content  # type: ignore[index]
                assistant_content = messages[i + 1].content  # type: ignore[index]

                if len(user_content) > 20 and len(assistant_content) > 50:
                    fact = f"Q: {user_content[:200]}\nA: {assistant_content[:300]}"
                    facts.append(fact)

        return facts[:5]


def get_rag_pipeline(db: Session) -> RAGPipeline:
    return RAGPipeline(db)
