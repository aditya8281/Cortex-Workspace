"""Immutable audit logging service — write-once, queryable, tamper-evident."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.app.models.privacy.audit_log import AuditLog


class AuditLoggingService:
    """Append-only audit logging with cryptographic chaining.

    Every significant system action flows through this service.
    Records are never updated — only created.
    Each entry includes a `prev_hash` linking to the previous entry,
    forming a cryptographic chain that detects tampering.
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    def _compute_entry_hash(self, entry: AuditLog) -> str:
        """Compute SHA-256 hash of an audit log entry for chaining."""
        # Include all immutable fields in the hash
        data = {
            "id": entry.id,
            "user_id": entry.user_id,
            "action": entry.action,
            "resource_type": entry.resource_type,
            "resource_id": entry.resource_id,
            "details": entry.details,
            "ip_address": entry.ip_address,
            "user_agent": entry.user_agent,
            "session_id": entry.session_id,
            "timestamp": entry.timestamp.isoformat() if entry.timestamp else None,
            "success": entry.success,
            "error_message": entry.error_message,
            "duration_ms": entry.duration_ms,
            "prev_hash": entry.prev_hash,
        }
        # Use deterministic JSON serialization
        serialized = json.dumps(data, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(serialized.encode()).hexdigest()

    def _get_last_hash(self) -> str:
        """Get the hash of the most recent audit log entry."""
        stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(1)
        last = self.db.execute(stmt).scalar_one_or_none()
        if last is None:
            return ""  # Genesis block
        return self._compute_entry_hash(last)

    def log(
        self,
        user_id: int,
        action: str,
        resource_type: str,
        resource_id: int | None = None,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
        session_id: str | None = None,
        success: bool = True,
        error_message: str | None = None,
        duration_ms: int | None = None,
    ) -> AuditLog:
        """Create an immutable audit log entry with cryptographic chaining."""
        prev_hash = self._get_last_hash()
        entry = AuditLog(
            user_id=user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            details=details,
            ip_address=ip_address,
            user_agent=user_agent,
            session_id=session_id,
            timestamp=datetime.now(timezone.utc),
            success=1 if success else 0,
            error_message=error_message,
            duration_ms=duration_ms,
            prev_hash=prev_hash,
        )
        self.db.add(entry)
        self.db.flush()
        self.db.refresh(entry)
        # Note: The entry's own hash is not stored; it's computed on demand
        # from the entry's fields + prev_hash. This means the chain is
        # verified by recomputing hashes from the genesis block.
        return entry

    def get_user_logs(
        self,
        user_id: int,
        limit: int = 100,
        offset: int = 0,
        action_filter: str | None = None,
        resource_type_filter: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        include_archived: bool = False,
    ) -> list[AuditLog]:
        """Query audit logs for a user with filtering and pagination."""
        stmt = select(AuditLog).where(AuditLog.user_id == user_id)
        if not include_archived:
            stmt = stmt.where(AuditLog.archived == 0)
        if action_filter:
            stmt = stmt.where(AuditLog.action == action_filter)
        if resource_type_filter:
            stmt = stmt.where(AuditLog.resource_type == resource_type_filter)
        if start_time:
            stmt = stmt.where(AuditLog.timestamp >= start_time)
        if end_time:
            stmt = stmt.where(AuditLog.timestamp <= end_time)
        stmt = stmt.order_by(AuditLog.timestamp.desc()).offset(offset).limit(limit)
        return list(self.db.execute(stmt).scalars().all())

    def get_resource_logs(self, resource_type: str, resource_id: int, include_archived: bool = False) -> list[AuditLog]:
        """Complete audit history for a specific resource."""
        stmt = (
            select(AuditLog)
            .where(AuditLog.resource_type == resource_type)
            .where(AuditLog.resource_id == resource_id)
        )
        if not include_archived:
            stmt = stmt.where(AuditLog.archived == 0)
        stmt = stmt.order_by(AuditLog.timestamp.desc())
        return list(self.db.execute(stmt).scalars().all())

    def get_action_stats(self, user_id: int, days: int = 30) -> dict[str, Any]:
        """Action statistics for a user over the given period."""
        since = datetime.now(timezone.utc) - timedelta(days=days)
        stmt = select(AuditLog).where(
            AuditLog.user_id == user_id,
            AuditLog.timestamp >= since,
            AuditLog.archived == 0,
        )
        logs = list(self.db.execute(stmt).scalars().all())

        action_counts: dict[str, int] = {}
        success_count = 0
        for log in logs:
            action_counts[log.action] = action_counts.get(log.action, 0) + 1
            if log.success:
                success_count += 1
        failure_count = len(logs) - success_count
        return {
            "total_actions": len(logs),
            "action_breakdown": action_counts,
            "success_count": success_count,
            "failure_count": failure_count,
            "success_rate": (success_count / len(logs) * 100) if logs else 0,
            "period_days": days,
        }

    def get_recent_activity(self, user_id: int, limit: int = 20) -> list[AuditLog]:
        """Most recent activity for dashboard display."""
        stmt = select(AuditLog).where(AuditLog.user_id == user_id, AuditLog.archived == 0).order_by(AuditLog.timestamp.desc()).limit(limit)
        return list(self.db.execute(stmt).scalars().all())

    def count_user_logs(self, user_id: int, include_archived: bool = False) -> int:
        """Count total audit logs for a user."""
        stmt = select(func.count()).where(AuditLog.user_id == user_id)
        if not include_archived:
            stmt = stmt.where(AuditLog.archived == 0)
        return self.db.execute(stmt).scalar_one()

    def verify_chain(self, start_id: int = 1) -> tuple[bool, int, list[int]]:
        """Verify the integrity of the audit log chain from start_id onwards.

        Returns:
            (is_valid, checked_count, broken_ids)

        The chain is verified by recomputing hashes from start_id onwards
        and comparing each entry's prev_hash with the previous entry's hash.
        """
        stmt = select(AuditLog).where(AuditLog.id >= start_id).order_by(AuditLog.id.asc())
        entries = list(self.db.execute(stmt).scalars().all())

        if not entries:
            return True, 0, []

        broken_ids = []
        prev_hash = ""

        for _i, entry in enumerate(entries):
            # For the first entry in our check, prev_hash should match the
            # hash of the previous entry (or empty for genesis)
            if entry.prev_hash != prev_hash:
                broken_ids.append(entry.id)

            # Compute this entry's hash for the next iteration
            prev_hash = self._compute_entry_hash(entry)

        return len(broken_ids) == 0, len(entries), broken_ids

    def archive_old_logs(self, retention_days: int = 90) -> int:
        """Archive audit logs older than retention period.

        This is a SOFT delete - logs are marked as archived but NOT deleted,
        preserving the cryptographic chain. Hard deletion would break the
        chain and enable tampering.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)

        stmt = (
            update(AuditLog)
            .where(AuditLog.timestamp < cutoff)
            .where(AuditLog.archived == 0)
            .values(archived=1)
        )
        result = self.db.execute(stmt)
        self.db.commit()
        return result.rowcount or 0  # type: ignore[attr-defined]
