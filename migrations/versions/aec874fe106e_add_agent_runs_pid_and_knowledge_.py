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
    """Surgical upgrade — only add missing columns/table, no destructive changes."""

    # ── agent_runs: add pid and state_snapshot ──
    op.add_column("agent_runs", sa.Column("pid", sa.Integer(), nullable=True))
    op.add_column("agent_runs", sa.Column("state_snapshot", sa.Text(), nullable=True))
    op.create_index(op.f("ix_agent_runs_pid"), "agent_runs", ["pid"], unique=False)

    # ── knowledge_entries: new table ──
    op.create_table(
        "knowledge_entries",
        sa.Column("id", sa.Integer(), primary_key=True, index=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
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
    """Reverse the upgrade."""
    op.drop_table("knowledge_entries")
    op.drop_index(op.f("ix_agent_runs_pid"), table_name="agent_runs")
    op.drop_column("agent_runs", "state_snapshot")
    op.drop_column("agent_runs", "pid")
