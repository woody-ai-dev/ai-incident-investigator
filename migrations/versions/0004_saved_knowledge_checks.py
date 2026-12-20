"""Persist the latest cited knowledge checks for each saved investigation."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004_saved_knowledge_checks"
down_revision = "0003_llm_usage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "investigations",
        sa.Column("knowledge_checks_payload", sa.JSON().with_variant(JSONB(), "postgresql")),
    )


def downgrade() -> None:
    op.drop_column("investigations", "knowledge_checks_payload")
