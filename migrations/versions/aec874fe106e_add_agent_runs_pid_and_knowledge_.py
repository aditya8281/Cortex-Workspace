"""Add agent_runs.pid and knowledge_entries table (hand-written, surgical)

Revision ID: aec874fe106e
Revises: ff1234567890
Create Date: 2026-07-04 17:50:06.865758

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "aec874fe106e"
down_revision: Union[str, None] = "ff1234567890"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    """Surgical upgrade — only add missing columns/table, no destructive changes.

    Both objects already exist by this point in the chain:
    - ``agent_runs.pid`` / ``state_snapshot`` were added in 6226c3a2cb5e.
    - ``knowledge_entries`` was created in the consolidated baseline.
    This migration is kept for environments stamped before the baseline
    consolidation, so every step is guarded by an existence check.
    """
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # ── agent_runs: add pid and state_snapshot if missing ──
    existing_columns = {c["name"] for c in inspector.get_columns("agent_runs")}
    if "pid" not in existing_columns:
        op.add_column("agent_runs", sa.Column("pid", sa.Integer(), nullable=True))
    if "state_snapshot" not in existing_columns:
        op.add_column("agent_runs", sa.Column("state_snapshot", sa.Text(), nullable=True))

    existing_indexes = {i["name"] for i in inspector.get_indexes("agent_runs")}
    if op.f("ix_agent_runs_pid") not in existing_indexes:
        op.create_index(op.f("ix_agent_runs_pid"), "agent_runs", ["pid"], unique=False)

    # ── knowledge_entries: create only if missing ──
    if not inspector.has_table("knowledge_entries"):
        op.create_table(
            "knowledge_entries",
            sa.Column("id", sa.Integer(), primary_key=True, index=True),
            sa.Column(
                "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
            ),
            sa.Column("category", sa.String(64), nullable=False, index=True),
            sa.Column("title", sa.String(512), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("source_path", sa.String(1024), nullable=True, index=True),
            sa.Column("source_key", sa.String(512), nullable=True, index=True),
            sa.Column("embedding_id", sa.String(128), nullable=True, index=True),
            sa.Column("tags", sa.Text(), nullable=True),
            sa.Column("vector_collection", sa.String(64), nullable=False, server_default=sa.text("'cortex_docs'")),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        )


def downgrade() -> None:
    """No-op.

    Every object this revision references is owned by an earlier revision
    (baseline / 6226c3a2cb5e), so dropping them here would corrupt the
    schema for the revision we downgrade to.
    """
    pass
