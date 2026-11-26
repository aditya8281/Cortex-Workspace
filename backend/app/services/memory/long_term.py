from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from backend.app.core.vector_db import VectorDB, get_vector_db
from backend.app.models.memory.long_term_memory import LongTermMemory
from backend.app.services.intelligence.embedding_service import EmbeddingService, get_embedding_service
from backend.app.services.memory.retrieval import MEMORY_COLLECTION, memory_point_id

if TYPE_CHECKING:
    from backend.app.services.storage.user_workspace import UserWorkspace

logger = logging.getLogger(__name__)

CATEGORIES = ("preference", "pattern", "correction", "fact", "context", "personality")
USAGE_REINFORCEMENT_INCREMENT = 0.005


class LongTermMemoryService:
    """Dual-write memory service — DB + filesystem simultaneously.

    When a workspace is provided, all writes go to both DB and filesystem.
    Filesystem is the durable backup; DB enables SQL search/query.
    """

    def __init__(
        self,
        db: Session,
        workspace: UserWorkspace | None = None,
        embedding_service: EmbeddingService | None = None,
        vector_db: VectorDB | None = None,
    ):
        self.db = db
        self._ws = workspace
        self._embedding_service = embedding_service
        self._vector_db = vector_db

    # ── Helpers ───────────────────────────────────────────────────────

    def _filesystem_id(self, db_id: int) -> int:
        """MemoryStore uses its own numeric IDs. Negate the DB id to avoid
        collision — the sign tells us this entry originated from Postgres."""
        return -(db_id + 1)

    def _store_ids_from_db(self, db_memory: LongTermMemory) -> dict:
        """Build fields for MemoryStore, keyed by the fs ID."""
        return {
            "id": self._filesystem_id(db_memory.id),
            "category": db_memory.category,
            "title": db_memory.title,
            "content": db_memory.content,
            "confidence": db_memory.confidence,
            "source": db_memory.source or "",
            "source_id": db_memory.source_id,
            "access_count": db_memory.access_count,
            "created_at": db_memory.created_at.timestamp() if db_memory.created_at else time.time(),
        }

    # ── CRUD ──────────────────────────────────────────────────────────

    def create(
        self,
        user_id: int,
        category: str,
        title: str,
        content: str,
        source: str | None = None,
        source_id: int | None = None,
        tags: list | None = None,
    ) -> LongTermMemory:
        if category not in CATEGORIES:
            raise ValueError(f"Invalid category: {category}. Must be one of {CATEGORIES}")

        # Fix dual-write race (P1-34): write to filesystem FIRST, then DB.
        # If filesystem write fails, we never commit to DB.
        # If DB commit fails after filesystem write, the filesystem entry
        # becomes orphaned but harmless (no DB reference to it).
        if self._ws:
            try:
                # Create a temporary entry for filesystem write
                temp_entry = {
                    "id": 0,  # Placeholder, will be replaced after DB commit
                    "category": category,
                    "title": title,
                    "content": content,
                    "confidence": 0.5,
                    "source": source or "",
                    "source_id": source_id,
                    "access_count": 0,
                    "created_at": time.time(),
                }
                memories = self._ws.memory.load_memories()
                # Check for duplicate by title + content hash
                content_hash = hash((title, content))
                dupes = [m for m in memories if hash((m.get("title", ""), m.get("content", ""))) == content_hash]
                if dupes:
                    existing = dupes[0]
                    existing.update(temp_entry)
                    logger.debug("Updated duplicate memory '%s' in filesystem", title)
                else:
                    memories.append(temp_entry)
                self._ws.memory.save_memories(memories)
            except Exception as exc:
                logger.warning("Filesystem memory write failed for '%s': %s", title, exc)
                raise  # Re-raise to prevent DB commit

        # Only commit to DB after filesystem write succeeds
        memory = LongTermMemory(
            user_id=user_id,
            category=category,
            title=title,
            content=content,
            source=source,
            source_id=source_id,
            tags=tags or [],
            confidence=0.5,
            access_count=0,
        )
        self.db.add(memory)
        self.db.commit()
        self.db.refresh(memory)

        # Update filesystem entry with actual DB ID
        if self._ws:
            try:
                memories = self._ws.memory.load_memories()
                # Find and update the temporary entry with real DB ID
                for m in memories:
                    if m.get("id") == 0 and m.get("title") == title and m.get("content") == content:
                        m["id"] = self._filesystem_id(memory.id)
                        m["source"] = source or ""
                        m["source_id"] = source_id
                        m["tags"] = tags or []
                        m["created_at"] = memory.created_at.timestamp() if memory.created_at else time.time()
                        break
                self._ws.memory.save_memories(memories)
            except Exception as exc:
                logger.warning("Failed to update filesystem memory with DB ID for '%s': %s", title, exc)
                # Non-fatal: memory exists in DB, filesystem will be synced later

        self._index_embedding(memory)
        return memory

    def update(
        self,
        user_id: int,
        memory_id: int,
        *,
        category: str | None = None,
        title: str | None = None,
        content: str | None = None,
        confidence: float | None = None,
        source: str | None = None,
        source_id: int | None = None,
        tags: list | None = None,
    ) -> LongTermMemory | None:
        """Update one user-owned memory and refresh its vector representation."""
        if category is not None and category not in CATEGORIES:
            raise ValueError(f"Invalid category: {category}. Must be one of {CATEGORIES}")

        memory = (
            self.db.query(LongTermMemory)
            .filter(
                LongTermMemory.id == memory_id,
                LongTermMemory.user_id == user_id,
            )
            .first()
        )
        if memory is None:
            return None

        if category is not None:
            memory.category = category
        if title is not None:
            memory.title = title
        if content is not None:
            memory.content = content
        if confidence is not None:
            memory.confidence = max(0.0, min(1.0, confidence))
        if source is not None:
            memory.source = source
        if source_id is not None:
            memory.source_id = source_id
        if tags is not None:
            memory.tags = tags

        # Fix dual-write race (P1-34): write to filesystem FIRST, then DB.
        if self._ws:
            try:
                memories = self._ws.memory.load_memories()
                # Find and update the existing entry
                fs_id = self._filesystem_id(memory.id)
                for m in memories:
                    if m.get("id") == fs_id:
                        m["category"] = memory.category
                        m["title"] = memory.title
                        m["content"] = memory.content
                        m["confidence"] = memory.confidence
                        m["source"] = memory.source or ""
                        m["source_id"] = memory.source_id
                        m["tags"] = memory.tags or []
                        m["access_count"] = memory.access_count
                        break
                self._ws.memory.save_memories(memories)
            except Exception as exc:
                logger.warning("Filesystem memory update failed for id %d: %s", memory_id, exc)
                raise  # Re-raise to prevent DB commit

        memory.embedding_id = None
        self.db.commit()
        self.db.refresh(memory)
        self._index_embedding(memory)
        return memory

    def _index_embedding(self, memory: LongTermMemory) -> bool:
        """Embed and upsert one long-term memory without rolling back its DB row."""
        try:
            embedding_service = self._embedding_service or get_embedding_service()
            vector_db = self._vector_db or get_vector_db()
            vector = embedding_service.embed_strict(f"{memory.title}\n{memory.content}")
            point_id = memory_point_id(memory.id)
            payload = {
                "user_id": memory.user_id,
                "memory_id": memory.id,
                "category": memory.category,
                "confidence": memory.confidence,
                "created_at": memory.created_at.isoformat() if memory.created_at else None,
            }
            succeeded = vector_db.upsert(
                MEMORY_COLLECTION,
                [{"id": point_id, "vector": vector, "payload": payload}],
            )
        except Exception as exc:
            logger.warning("Memory %d embedding failed: %s", memory.id, exc)
            return False

        if succeeded is not True:
            logger.warning("Qdrant did not confirm memory %d embedding", memory.id)
            return False

        try:
            memory.embedding_id = str(point_id)
            self.db.commit()
            self.db.refresh(memory)
            return True
        except Exception as exc:
            logger.warning("Memory %d embedding ID update failed: %s", memory.id, exc)
            self.db.rollback()
            return False

    def reinforce(
        self,
        user_id: int,
        memory_id: int,
        amount: float = 0.1,
    ) -> LongTermMemory | None:
        """Reinforce one active memory owned by ``user_id``.

        The explicit manual endpoint keeps its historical ``+0.1`` amount;
        protocol usage reinforcement goes through ``USAGE_REINFORCEMENT_INCREMENT``.
        """
        memory = (
            self.db.query(LongTermMemory)
            .filter(
                LongTermMemory.id == memory_id,
                LongTermMemory.user_id == user_id,
                LongTermMemory.is_active.is_(True),
            )
            .first()
        )
        if memory is None:
            return None
        return self._apply_reinforcement(memory, amount)

    def _apply_reinforcement(self, memory: LongTermMemory, amount: float) -> LongTermMemory:
        memory.confidence = min(1.0, memory.confidence + amount)
        memory.access_count += 1
        memory.last_accessed_at = datetime.now(timezone.utc)
        self.db.commit()
        self.db.refresh(memory)

        if self._ws:
            try:
                fs_id = self._filesystem_id(memory.id)
                self._ws.memory.reinforce_memory(fs_id, amount)
            except Exception as exc:
                logger.debug("Filesystem memory reinforce failed: %s", exc)

        return memory

    def decay(self, user_id: int) -> int:
        """Apply protocol decay to active long-term memories for one user."""
        from backend.app.services.memory.consolidation import MemoryConsolidator

        report = MemoryConsolidator(self.db).decay_and_prune_user(user_id)
        return report.memories_decayed

    def search(
        self,
        user_id: int,
        query: str | None = None,
        category: str | None = None,
        min_confidence: float = 0.1,
        limit: int = 20,
    ) -> list[LongTermMemory]:
        q = self.db.query(LongTermMemory).filter(
            LongTermMemory.user_id == user_id,
            LongTermMemory.is_active == True,  # noqa: E712
            LongTermMemory.confidence >= min_confidence,
        )
        if category:
            q = q.filter(LongTermMemory.category == category)
        if query:
            # Escape wildcards to prevent SQL injection / logic bypass
            safe_query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like_pattern = f"%{safe_query}%"
            q = q.filter(
                LongTermMemory.title.ilike(like_pattern, escape="\\")
                | LongTermMemory.content.ilike(like_pattern, escape="\\")
            )
        results = q.order_by(LongTermMemory.confidence.desc()).limit(limit).all()

        # Filesystem fallback: if Postgres returned nothing, try filesystem
        if not results and self._ws:
            try:
                fs_memories = self._ws.memory.search_memories(
                    query=query or "",
                    min_confidence=min_confidence,
                    limit=limit,
                )
                # Convert filesystem dicts to LongTermMemory objects
                for m in fs_memories:
                    ltm = LongTermMemory(
                        id=abs(m.get("id", 0)) - 1 if m.get("id", 0) < 0 else m.get("id", 0),
                        user_id=user_id,
                        category=m.get("category", "fact"),
                        title=m.get("title", ""),
                        content=m.get("content", ""),
                        confidence=m.get("confidence", 0.5),
                        source=m.get("source", ""),
                        source_id=m.get("source_id"),
                        tags=[],
                        access_count=m.get("access_count", 0),
                        is_active=True,
                    )
                    results.append(ltm)
            except Exception as exc:
                logger.debug("Filesystem memory search failed: %s", exc)

        return results

    def list_by_category(self, user_id: int) -> dict[str, list[LongTermMemory]]:
        memories = self.search(user_id, min_confidence=0.0)
        grouped: dict[str, list[LongTermMemory]] = {cat: [] for cat in CATEGORIES}
        for m in memories:
            if m.category in grouped:
                grouped[m.category].append(m)
        return grouped

    def get_stats(self, user_id: int) -> dict:
        memories = self.db.query(LongTermMemory).filter(LongTermMemory.user_id == user_id).all()
        active = [m for m in memories if m.is_active]
        return {
            "total": len(memories),
            "active": len(active),
            "by_category": {cat: len([m for m in active if m.category == cat]) for cat in CATEGORIES},
            "avg_confidence": sum(m.confidence for m in active) / len(active) if active else 0,
        }
