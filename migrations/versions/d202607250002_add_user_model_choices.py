"""add per-user default and background chat models

Lets each account pick the model its conversations use and the model that
runs background work (memory extraction), instead of only being able to set
them server-wide in the environment.

Revision ID: d202607250002
Revises: d202607250001
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "d202607250002"
down_revision: str | None = "d202607250001"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "user_model_settings",
        sa.Column("default_model", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "user_model_settings",
        sa.Column("background_model", sa.String(length=255), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("user_model_settings", "background_model")
    op.drop_column("user_model_settings", "default_model")
