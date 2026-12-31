"""Track changes to saved knowledge checks for conditional writes."""

import sqlalchemy as sa
from alembic import op

revision = "0006_knowledge_check_revision"
down_revision = "0005_knowledge_check_usage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "investigations",
        sa.Column("knowledge_checks_revision", sa.BigInteger(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("investigations", "knowledge_checks_revision")
