"""Retain the outcome of the last unfinished knowledge generation."""

import sqlalchemy as sa
from alembic import op

revision = "0008_knowledge_generation_result"
down_revision = "0007_knowledge_generation_lease"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "investigations",
        sa.Column(
            "knowledge_generation_failed", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_column("investigations", "knowledge_generation_failed")
