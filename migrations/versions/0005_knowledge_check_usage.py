"""Record usage for each successfully saved knowledge check generation."""

from datetime import UTC, datetime
from decimal import Decimal

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005_knowledge_check_usage"
down_revision = "0004_saved_knowledge_checks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    usage = op.create_table(
        "knowledge_check_usage",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "investigation_id",
            sa.Uuid(),
            sa.ForeignKey("investigations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("input_tokens", sa.BigInteger()),
        sa.Column("cached_input_tokens", sa.BigInteger()),
        sa.Column("output_tokens", sa.BigInteger()),
        sa.Column("total_tokens", sa.BigInteger()),
        sa.Column("estimated_cost_usd", sa.Numeric(24, 12)),
    )

    investigations = sa.table(
        "investigations",
        sa.column("id", sa.Uuid()),
        sa.column("knowledge_checks_payload", sa.JSON().with_variant(JSONB(), "postgresql")),
    )
    recorded = investigations.c.knowledge_checks_payload["generation_usage"]
    statement = (
        sa.select(investigations.c.id, recorded)
        .where(recorded["started_at"].as_string().is_not(None))
        .execution_options(yield_per=500)
    )
    token_columns = ("input_tokens", "cached_input_tokens", "output_tokens", "total_tokens")
    connection = op.get_bind()
    with connection.execute(statement) as rows:
        for batch in rows.partitions():
            values = []
            for investigation_id, snapshot in batch:
                tokens = snapshot["tokens"] or {}
                cost = snapshot["estimated_cost_usd"]
                values.append(
                    {
                        "investigation_id": investigation_id,
                        "started_at": datetime.fromisoformat(snapshot["started_at"]).astimezone(
                            UTC
                        ),
                        "estimated_cost_usd": Decimal(cost) if cost is not None else None,
                        **{name: tokens.get(name) for name in token_columns},
                    }
                )
            connection.execute(usage.insert(), values)
    op.create_index("ix_knowledge_check_usage_started_at", "knowledge_check_usage", ["started_at"])


def downgrade() -> None:
    op.drop_index("ix_knowledge_check_usage_started_at", table_name="knowledge_check_usage")
    op.drop_table("knowledge_check_usage")
