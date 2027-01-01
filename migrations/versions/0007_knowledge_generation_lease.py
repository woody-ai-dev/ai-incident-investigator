"""Reserve active knowledge check generations per investigation."""

import sqlalchemy as sa
from alembic import op

revision = "0007_knowledge_generation_lease"
down_revision = "0006_knowledge_check_revision"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("investigations", sa.Column("knowledge_generation_id", sa.Uuid()))
    op.add_column(
        "investigations",
        sa.Column("knowledge_generation_until", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    op.drop_column("investigations", "knowledge_generation_until")
    op.drop_column("investigations", "knowledge_generation_id")
