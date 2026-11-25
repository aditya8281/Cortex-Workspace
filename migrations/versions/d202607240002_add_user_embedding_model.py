"""Add user_model_settings.embedding_model.

Embedding models are not chat models. Users pick the embedding model used to
index their documents and memories here, instead of it appearing in the
conversation model picker.

Revision ID: d202607240002
Revises: d202607240001
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "d202607240002"
down_revision: str | None = "d202607240001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_model_settings", sa.Column("embedding_model", sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column("user_model_settings", "embedding_model")
