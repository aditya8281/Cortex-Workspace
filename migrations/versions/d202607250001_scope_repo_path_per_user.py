"""scope repo_indexes.repo_path per user

Two accounts can index the same folder. The unique constraint on
``repo_path`` alone made the second account fail with a duplicate-key
error, and it tied the index to whoever registered the folder first.

Revision ID: d202607250001
Revises: d202607240002
"""

from __future__ import annotations

from alembic import op

revision: str = "d202607250001"
down_revision: str | None = "d202607240002"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.drop_constraint(
        "repo_indexes_repo_path_key",
        "repo_indexes",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_repo_indexes_user_path",
        "repo_indexes",
        ["user_id", "repo_path"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_repo_indexes_user_path",
        "repo_indexes",
        type_="unique",
    )
    op.create_unique_constraint(
        "repo_indexes_repo_path_key",
        "repo_indexes",
        ["repo_path"],
    )
