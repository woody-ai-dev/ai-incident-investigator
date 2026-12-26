from datetime import UTC, datetime, timedelta
from decimal import Decimal

from pydantic import ValidationError
from sqlalchemy import BigInteger, Engine, RowMapping, cast, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.sql.elements import Label

from ai_incident_investigator.investigations.ports import StorageError
from ai_incident_investigator.storage.models import (
    InvestigationRow,
    KnowledgeCheckUsageRow,
    LLMUsageRow,
)
from ai_incident_investigator.usage.models import (
    KnowledgeCheckCall,
    LargeAnalysis,
    UsageDashboard,
    UsageDay,
    UsageQuery,
    UsageTotals,
)


def _call_values(row: RowMapping) -> dict[str, object]:
    started = row["started_at"]
    return {**row, "started_at": started.replace(tzinfo=UTC) if started.tzinfo is None else started}


def _total_columns(
    table: type[LLMUsageRow] | type[KnowledgeCheckUsageRow],
) -> tuple[Label[int] | Label[Decimal | None], ...]:
    return (
        func.count().label("calls"),
        func.count(table.total_tokens).label("reported_calls"),
        func.count(table.estimated_cost_usd).label("priced_calls"),
        *(
            cast(func.coalesce(func.sum(column), 0), BigInteger).label(column.key)
            for column in (
                table.input_tokens,
                table.cached_input_tokens,
                table.output_tokens,
                table.total_tokens,
            )
        ),
        func.coalesce(func.sum(table.estimated_cost_usd), 0).label("estimated_cost_usd"),
    )


class SqlAlchemyUsageReader:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def read(self, query: UsageQuery) -> UsageDashboard:
        end = datetime.now(UTC)
        start = end.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
            days=query.days - 1
        )
        table = LLMUsageRow
        day = func.date(
            func.timezone("UTC", table.started_at)
            if self._engine.dialect.name == "postgresql"
            else table.started_at
        )
        window = (table.started_at >= start, table.started_at < end)
        grouped = select(day.label("day"), *_total_columns(table)).where(*window).group_by(day)
        check_table = KnowledgeCheckUsageRow
        check_window = (check_table.started_at >= start, check_table.started_at < end)
        check_totals = select(*_total_columns(check_table)).where(*check_window)
        recent_checks = (
            select(
                check_table.id.label("usage_id"),
                check_table.investigation_id,
                InvestigationRow.service,
                InvestigationRow.environment,
                check_table.started_at,
                check_table.total_tokens,
                check_table.estimated_cost_usd,
            )
            .join(InvestigationRow, InvestigationRow.id == check_table.investigation_id)
            .where(*check_window)
            .order_by(check_table.started_at.desc(), check_table.id.desc())
            .limit(5)
        )
        ranking = {
            "tokens": table.total_tokens,
            "cost": table.estimated_cost_usd,
            "duration": table.duration_ms,
        }[query.sort]
        largest = (
            select(
                table.investigation_id,
                InvestigationRow.service,
                InvestigationRow.environment,
                table.started_at,
                table.duration_ms,
                table.total_tokens,
                table.estimated_cost_usd,
            )
            .join(InvestigationRow, InvestigationRow.id == table.investigation_id)
            .where(*window, ranking.is_not(None))
            .order_by(ranking.desc(), table.started_at.desc(), table.investigation_id.desc())
            .limit(5)
        )
        try:
            with self._engine.connect() as connection:
                if self._engine.dialect.name == "postgresql":
                    connection = connection.execution_options(isolation_level="REPEATABLE READ")
                with connection.begin():
                    by_day = {
                        str(row["day"]): UsageDay.model_validate(dict(row))
                        for row in connection.execute(grouped).mappings()
                    }
                    leaders = [
                        LargeAnalysis.model_validate(_call_values(row))
                        for row in connection.execute(largest).mappings()
                    ]
                    knowledge_check_totals = UsageTotals.model_validate(
                        dict(connection.execute(check_totals).mappings().one())
                    )
                    recent_knowledge_check_calls = [
                        KnowledgeCheckCall.model_validate(_call_values(row))
                        for row in connection.execute(recent_checks).mappings()
                    ]
            days = [start.date() + timedelta(days=index) for index in range(query.days)]
            daily = [by_day.get(day.isoformat(), UsageDay(day=day)) for day in days]
            totals = UsageTotals.model_validate(
                {
                    name: sum(
                        (getattr(item, name) for item in daily),
                        Decimal(0) if name == "estimated_cost_usd" else 0,
                    )
                    for name in UsageTotals.model_fields
                }
            )
            return UsageDashboard(
                generated_at=end,
                start_time=start,
                end_time=end,
                totals=totals,
                daily=daily,
                largest=leaders,
                knowledge_check_totals=knowledge_check_totals,
                recent_knowledge_check_calls=recent_knowledge_check_calls,
            )
        except (SQLAlchemyError, ValidationError) as exc:
            raise StorageError("Usage statistics could not be loaded") from exc
