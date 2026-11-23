"""Add documents.user_id so indexed documents are scoped to their owner.

Documents were previously global: the vector payload carried no owner and
the search path queried the whole `cortex_docs` collection, so one user's
documents were retrievable by another. Documents are indexed on behalf of a
user (repo index or vault upload), so the owner is recorded now.

Revision ID: d202607240001
Revises: bc7bd8c1b17b
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "d202607240001"
down_revision: str | None = "bc7bd8c1b17b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("user_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_documents_user_id_users",
        "documents",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_documents_user_id", "documents", ["user_id"], unique=False)

    # Backfill the owner for documents that were indexed from a repo path.
    op.execute(
        """
        UPDATE documents d
           SET user_id = r.user_id
          FROM repo_indexes r
         WHERE d.user_id IS NULL
           AND d.path LIKE r.repo_path || '%%'
        """
    )


def downgrade() -> None:
    op.drop_index("ix_documents_user_id", table_name="documents")
    op.drop_constraint("fk_documents_user_id_users", "documents", type_="foreignkey")
    op.drop_column("documents", "user_id")
