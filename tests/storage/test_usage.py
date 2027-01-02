from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, func, select, text, update

from ai_incident_investigator.investigations.ports import (
    KnowledgeChecksConflict,
    KnowledgeGenerationInProgress,
    StorageError,
)
from ai_incident_investigator.investigations.records import StoredInvestigation
from ai_incident_investigator.investigations.reports import InvestigationReport
from ai_incident_investigator.investigations.schemas import InvestigationRequest
from ai_incident_investigator.knowledge.recommendations import (
    KnowledgeRecommendations,
    SavedKnowledgeChecks,
)
from ai_incident_investigator.llm.accounting import capture_usage
from ai_incident_investigator.storage.models import InvestigationRow, LLMUsageRow
from ai_incident_investigator.storage.repository import SqlAlchemyInvestigationStore
from ai_incident_investigator.storage.usage import SqlAlchemyUsageReader
from ai_incident_investigator.usage.models import UsageQuery


def make_record(
    started_at: datetime, *, tokens: int | None = 1000, priced: bool = True
) -> StoredInvestigation:
    usage = capture_usage(
        {
            "model": "gpt-4.1-mini-2025-04-14" if priced else "unknown",
            "service_tier": "default",
            "usage": {
                "input_tokens": tokens,
                "input_tokens_details": {"cached_tokens": 0},
                "output_tokens": 0,
                "total_tokens": tokens,
            }
            if tokens is not None
            else None,
        },
        requested_model="gpt-4.1-mini-2025-04-14",
        started_at=started_at,
        duration_ms=1000,
    )
    return StoredInvestigation(
        id=uuid4(),
        duration_ms=1500,
        request=InvestigationRequest(
            service="order-service",
            environment="local",
            start_time=started_at - timedelta(minutes=5),
            end_time=started_at,
        ),
        report=InvestigationReport(
            analysis_status="failed",
            summary="Analysis unavailable.",
            evidence=[],
            findings=[],
            hypotheses=[],
            recommended_checks=[],
            missing_data=["Logs unavailable."],
            llm_usage=usage,
        ),
    )


def test_usage_is_saved_atomically_and_round_trips(storage_engine: Engine) -> None:
    record = make_record(datetime.now(UTC) - timedelta(seconds=1))
    store = SqlAlchemyInvestigationStore(storage_engine)
    store.save(record)
    assert store.get(record.id) == record
    with pytest.raises(StorageError):
        store.save(record)
    with storage_engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(LLMUsageRow)) == 1
        assert connection.scalar(select(func.count()).select_from(InvestigationRow)) == 1


def test_dashboard_groups_utc_days_and_keeps_unknowns(storage_engine: Engine) -> None:
    now = datetime.now(UTC)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    store = SqlAlchemyInvestigationStore(storage_engine)
    records = [
        make_record(today - timedelta(seconds=1)),
        make_record(today - timedelta(seconds=2), tokens=2000, priced=False),
        make_record(today - timedelta(seconds=3), tokens=None),
        make_record(today - timedelta(days=40)),
    ]
    for record in records:
        store.save(record)
    dashboard = SqlAlchemyUsageReader(storage_engine).read(UsageQuery(days=7))
    assert len(dashboard.daily) == 7
    assert dashboard.totals.calls == 3
    assert dashboard.totals.reported_calls == 2
    assert dashboard.totals.priced_calls == 1
    assert dashboard.totals.total_tokens == 3000
    assert dashboard.totals.estimated_cost_usd == Decimal("0.0004")
    assert dashboard.daily[-2].calls == 3
    assert dashboard.daily[-1].calls == 0
    assert dashboard.largest[0].investigation_id == records[1].id
    by_cost = SqlAlchemyUsageReader(storage_engine).read(UsageQuery(sort="cost"))
    assert len(by_cost.largest) == 1
    by_time = SqlAlchemyUsageReader(storage_engine).read(UsageQuery(sort="duration"))
    assert len(by_time.largest) == 3


def test_old_snapshot_is_not_fabricated_as_zero_usage(storage_engine: Engine) -> None:
    record = make_record(datetime.now(UTC) - timedelta(seconds=1))
    record.report.llm_usage = None
    SqlAlchemyInvestigationStore(storage_engine).save(record)
    dashboard = SqlAlchemyUsageReader(storage_engine).read(UsageQuery())
    assert dashboard.totals.calls == 0
    assert dashboard.largest == []


def test_largest_is_bounded_to_five(storage_engine: Engine) -> None:
    now = datetime.now(UTC) - timedelta(seconds=1)
    store = SqlAlchemyInvestigationStore(storage_engine)
    for count in range(1, 8):
        store.save(make_record(now, tokens=count * 1000))
    result = SqlAlchemyUsageReader(storage_engine).read(UsageQuery())
    assert len(result.largest) == 5
    assert [item.total_tokens for item in result.largest] == [7000, 6000, 5000, 4000, 3000]


def test_saved_check_usage_includes_regenerations_and_respects_the_period(
    storage_engine: Engine,
) -> None:
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    store = SqlAlchemyInvestigationStore(storage_engine)
    record = make_record(today - timedelta(hours=1))
    store.save(record)
    checks = SavedKnowledgeChecks(
        configured_model="gpt-4.1-mini",
        recommendations=KnowledgeRecommendations(checks=(), limitations=("No supported checks.",)),
        passages=(),
    )
    store.save_knowledge_checks(record.id, checks)
    for days, tokens, priced in [(10, 5000, True), (2, 2500, False), (1, None, False)]:
        source = make_record(today - timedelta(days=days), tokens=tokens, priced=priced)
        checks = checks.model_copy(update={"generation_usage": source.report.llm_usage})
        store.save_knowledge_checks(record.id, checks)

    assert store.get_knowledge_checks(record.id).snapshot == checks
    reader = SqlAlchemyUsageReader(storage_engine)
    week = reader.read(UsageQuery(days=7))
    assert week.totals.calls == 1
    assert week.totals.total_tokens == 1000
    assert len(week.largest) == 1
    assert week.knowledge_check_totals.calls == 2
    assert week.knowledge_check_totals.total_tokens == 2500
    assert week.knowledge_check_totals.reported_calls == 1
    assert week.knowledge_check_totals.priced_calls == 0
    assert [call.total_tokens for call in week.recent_knowledge_check_calls] == [None, 2500]
    assert all(call.estimated_cost_usd is None for call in week.recent_knowledge_check_calls)
    assert all(call.investigation_id == record.id for call in week.recent_knowledge_check_calls)

    dashboard = reader.read(UsageQuery(days=30, sort="cost"))
    month = dashboard.knowledge_check_totals
    assert month.calls == 3
    assert month.total_tokens == 7500
    assert month.reported_calls == 2
    assert month.priced_calls == 1
    assert month.estimated_cost_usd == Decimal("0.002")
    assert [call.total_tokens for call in dashboard.recent_knowledge_check_calls] == [
        None,
        2500,
        5000,
    ]
    oldest = dashboard.recent_knowledge_check_calls[-1]
    assert oldest.started_at == today - timedelta(days=10)
    assert oldest.service == record.request.service
    assert oldest.environment == record.request.environment
    assert oldest.estimated_cost_usd == Decimal("0.002")

    with storage_engine.begin() as connection:
        connection.execute(text("DROP TABLE knowledge_check_usage"))
    with pytest.raises(StorageError, match="could not be saved"):
        store.save_knowledge_checks(
            record.id,
            checks.model_copy(update={"configured_model": "replacement"}),
        )
    assert store.get_knowledge_checks(record.id).snapshot == checks


def test_concurrent_check_saves_commit_one_result_and_one_usage_row(storage_engine: Engine) -> None:
    record = make_record(datetime.now(UTC) - timedelta(minutes=5))
    store = SqlAlchemyInvestigationStore(storage_engine)
    store.save(record)
    revision = store.get_knowledge_checks(record.id).revision
    ready = Barrier(2)

    def save_candidate(model: str) -> str | None:
        checks = SavedKnowledgeChecks(
            configured_model=model,
            recommendations=KnowledgeRecommendations(
                checks=(),
                limitations=("No supported checks.",),
            ),
            passages=(),
            generation_usage=record.report.llm_usage,
        )
        ready.wait(timeout=5)
        try:
            store.save_knowledge_checks(record.id, checks, expected_revision=revision)
        except KnowledgeChecksConflict:
            return None
        return model

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(save_candidate, ("first-model", "second-model")))

    winners = [model for model in outcomes if model is not None]
    assert len(winners) == 1
    latest = store.get_knowledge_checks(record.id)
    assert latest.revision == revision + 1
    assert latest.snapshot is not None and latest.snapshot.configured_model == winners[0]
    usage = SqlAlchemyUsageReader(storage_engine).read(UsageQuery()).knowledge_check_totals
    assert usage.calls == 1


def test_knowledge_generation_releases_reservation_on_failure(storage_engine: Engine) -> None:
    record = make_record(datetime.now(UTC) - timedelta(minutes=5))
    store = SqlAlchemyInvestigationStore(storage_engine)
    store.save(record)
    revision = store.get_knowledge_checks(record.id).revision

    with pytest.raises(ValueError, match="Provider failed"):
        with store.reserve_knowledge_generation(record.id, revision):
            assert store.get_knowledge_checks(record.id).generation_in_progress
            with pytest.raises(KnowledgeGenerationInProgress):
                with store.reserve_knowledge_generation(record.id, revision):
                    pytest.fail("A second request acquired the reservation")
            raise ValueError("Provider failed")
    assert not store.get_knowledge_checks(record.id).generation_in_progress
    assert store.get_knowledge_checks(record.id).generation_status == "failed"
    with store.reserve_knowledge_generation(record.id, revision):
        assert store.get_knowledge_checks(record.id).generation_status == "running"
        assert store.get_knowledge_checks(record.id).snapshot is None


def test_expired_generation_cannot_save_or_clear_its_successor(storage_engine: Engine) -> None:
    now = datetime.now(UTC)
    record = make_record(now - timedelta(minutes=5))
    store = SqlAlchemyInvestigationStore(storage_engine)
    store.save(record)
    revision = store.get_knowledge_checks(record.id).revision
    checks = SavedKnowledgeChecks(
        configured_model="gpt-4.1-mini",
        recommendations=KnowledgeRecommendations(checks=(), limitations=("No supported checks.",)),
        passages=(),
        generation_usage=record.report.llm_usage,
    )

    with ExitStack() as original:
        original_id = original.enter_context(
            store.reserve_knowledge_generation(record.id, revision)
        )
        with storage_engine.begin() as connection:
            connection.execute(
                update(InvestigationRow)
                .where(InvestigationRow.id == record.id)
                .values(knowledge_generation_until=now - timedelta(seconds=1))
            )
        assert not store.get_knowledge_checks(record.id).generation_in_progress
        assert store.get_knowledge_checks(record.id).generation_status == "expired"
        with store.reserve_knowledge_generation(record.id, revision) as successor_id:
            with pytest.raises(KnowledgeChecksConflict):
                store.save_knowledge_checks(
                    record.id, checks, expected_revision=revision, generation_id=original_id
                )
            original.close()
            assert store.get_knowledge_checks(record.id).generation_status == "running"
            with pytest.raises(KnowledgeGenerationInProgress):
                with store.reserve_knowledge_generation(record.id, revision):
                    pytest.fail("The expired request cleared the successor's reservation")
            store.save_knowledge_checks(
                record.id, checks, expected_revision=revision, generation_id=successor_id
            )

    latest = store.get_knowledge_checks(record.id)
    assert latest.snapshot == checks
    assert latest.generation_status == "idle"
    usage = SqlAlchemyUsageReader(storage_engine).read(UsageQuery()).knowledge_check_totals
    assert usage.calls == 1
    with store.reserve_knowledge_generation(record.id, latest.revision):
        assert latest.revision == revision + 1


def test_recent_check_calls_are_bounded_and_resolve_timestamp_ties(storage_engine: Engine) -> None:
    started_at = datetime.now(UTC) - timedelta(minutes=5)
    store = SqlAlchemyInvestigationStore(storage_engine)
    record = make_record(started_at)
    store.save(record)
    for tokens, start in [
        (1, started_at),
        (2, started_at),
        (3, started_at),
        (4, started_at),
        (5, started_at),
        (6, started_at),
        (7, started_at - timedelta(seconds=1)),
    ]:
        store.save_knowledge_checks(
            record.id,
            SavedKnowledgeChecks(
                configured_model="gpt-4.1-mini",
                recommendations=KnowledgeRecommendations(
                    checks=(), limitations=("No supported checks.",)
                ),
                passages=(),
                generation_usage=make_record(start, tokens=tokens).report.llm_usage,
            ),
        )

    dashboard = SqlAlchemyUsageReader(storage_engine).read(UsageQuery())
    assert dashboard.knowledge_check_totals.calls == 7
    assert [call.total_tokens for call in dashboard.recent_knowledge_check_calls] == [6, 5, 4, 3, 2]
    assert len({call.usage_id for call in dashboard.recent_knowledge_check_calls}) == 5


def test_migration_imports_only_existing_snapshot_usage(storage_engine: Engine) -> None:
    recorded = make_record(datetime.now(UTC) - timedelta(minutes=1))
    older = make_record(datetime.now(UTC) - timedelta(minutes=2))
    store = SqlAlchemyInvestigationStore(storage_engine)
    store.save(recorded)
    store.save(older)
    checks = SavedKnowledgeChecks(
        configured_model="gpt-4.1-mini",
        recommendations=KnowledgeRecommendations(checks=(), limitations=("No supported checks.",)),
        passages=(),
    )
    with storage_engine.begin() as connection:
        config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        config.attributes["connection"] = connection
        command.downgrade(config, "0004_saved_knowledge_checks")
        for record, usage in [(recorded, recorded.report.llm_usage), (older, None)]:
            snapshot = checks.model_copy(update={"generation_usage": usage})
            connection.execute(
                update(InvestigationRow)
                .where(InvestigationRow.id == record.id)
                .values(knowledge_checks_payload=snapshot.model_dump(mode="json"))
            )
        command.upgrade(config, "head")

    totals = SqlAlchemyUsageReader(storage_engine).read(UsageQuery()).knowledge_check_totals
    assert totals.calls == totals.reported_calls == totals.priced_calls == 1
    assert totals.total_tokens == 1000
    assert totals.estimated_cost_usd == Decimal("0.0004")
    latest = store.get_knowledge_checks(older.id)
    assert latest.snapshot == checks
    assert latest.revision == 0
