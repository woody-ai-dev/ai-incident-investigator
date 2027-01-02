import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import Engine, and_, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ai_incident_investigator.investigations.history import (
    HistoryCursor,
    InvestigationPage,
    InvestigationQuery,
    InvestigationSummary,
)
from ai_incident_investigator.investigations.ports import (
    KnowledgeChecksConflict,
    KnowledgeGenerationInProgress,
    KnowledgeGenerationStatus,
    StorageError,
    StoredKnowledgeChecks,
)
from ai_incident_investigator.investigations.records import StoredInvestigation
from ai_incident_investigator.knowledge.recommendations import SavedKnowledgeChecks
from ai_incident_investigator.storage.models import (
    InvestigationRow,
    KnowledgeCheckUsageRow,
    LLMUsageRow,
)
from ai_incident_investigator.usage.models import LLMUsage

logger = logging.getLogger(__name__)
KNOWLEDGE_GENERATION_LEASE = timedelta(minutes=2)


class SqlAlchemyInvestigationStore:
    def __init__(self, engine: Engine) -> None:
        self._sessions = sessionmaker(engine, class_=Session)

    def check_ready(self) -> None:
        try:
            with self._sessions() as session:
                session.execute(
                    select(
                        InvestigationRow,
                        InvestigationRow.knowledge_checks_payload,
                        InvestigationRow.knowledge_checks_revision,
                        InvestigationRow.knowledge_generation_id,
                        InvestigationRow.knowledge_generation_until,
                        InvestigationRow.knowledge_generation_failed,
                    ).limit(0)
                )
                session.execute(select(LLMUsageRow).limit(0))
                session.execute(select(KnowledgeCheckUsageRow).limit(0))
        except SQLAlchemyError as exc:
            raise StorageError("Investigation storage is unavailable or not migrated") from exc

    def save(self, record: StoredInvestigation) -> None:
        row = InvestigationRow(
            id=record.id,
            created_at=record.created_at.astimezone(UTC),
            schema_version=record.schema_version,
            service=record.request.service,
            environment=record.request.environment,
            duration_ms=record.duration_ms,
            configured_model=record.configured_model,
            prompt_sha256=record.prompt_sha256,
            request_payload=record.request.model_dump(mode="json"),
            report_payload=record.report.model_dump(mode="json"),
        )

        try:
            with self._sessions.begin() as session:
                session.add(row)
                if record.report.llm_usage is not None:
                    session.flush()
                    usage = record.report.llm_usage
                    session.add(
                        LLMUsageRow(
                            investigation_id=record.id,
                            duration_ms=usage.duration_ms,
                            **_usage_values(usage),
                        )
                    )
        except SQLAlchemyError as exc:
            raise StorageError("Investigation could not be saved") from exc

    def get(self, investigation_id: UUID) -> StoredInvestigation | None:
        try:
            with self._sessions() as session:
                row = session.get(InvestigationRow, investigation_id)
                if row is None:
                    return None

                # SQLite tests return naive datetimes; stored timestamps are always UTC.
                created_at = _utc(row.created_at)

                return StoredInvestigation.model_validate(
                    {
                        "id": row.id,
                        "created_at": created_at,
                        "schema_version": row.schema_version,
                        "duration_ms": row.duration_ms,
                        "configured_model": row.configured_model,
                        "prompt_sha256": row.prompt_sha256,
                        "request": row.request_payload,
                        "report": row.report_payload,
                    }
                )
        except (SQLAlchemyError, ValidationError) as exc:
            raise StorageError("Investigation could not be loaded") from exc

    def get_knowledge_checks(self, investigation_id: UUID) -> StoredKnowledgeChecks:
        try:
            with self._sessions() as session:
                row = session.execute(
                    select(
                        InvestigationRow.knowledge_checks_payload,
                        InvestigationRow.knowledge_checks_revision,
                        InvestigationRow.knowledge_generation_until > datetime.now(UTC),
                        InvestigationRow.knowledge_generation_failed,
                    ).where(InvestigationRow.id == investigation_id)
                ).one_or_none()
                if row is None:
                    raise StorageError("Investigation no longer exists")
                payload, revision, active, failed = row
                snapshot = (
                    SavedKnowledgeChecks.model_validate(payload) if payload is not None else None
                )
                generation_status: KnowledgeGenerationStatus
                if active is None:
                    generation_status = "failed" if failed else "idle"
                else:
                    generation_status = "running" if active else "expired"
                return StoredKnowledgeChecks(
                    snapshot=snapshot,
                    revision=revision,
                    generation_status=generation_status,
                )
        except (SQLAlchemyError, ValidationError) as exc:
            raise StorageError("Saved knowledge checks could not be loaded") from exc

    @contextmanager
    def reserve_knowledge_generation(
        self, investigation_id: UUID, expected_revision: int
    ) -> Iterator[UUID]:
        generation_id = uuid4()
        now = datetime.now(UTC)
        investigation = InvestigationRow.id == investigation_id
        revision = InvestigationRow.knowledge_checks_revision
        expiry = InvestigationRow.knowledge_generation_until
        try:
            with self._sessions.begin() as session:
                reserved = session.scalar(
                    update(InvestigationRow)
                    .where(
                        investigation,
                        revision == expected_revision,
                        or_(expiry.is_(None), expiry <= now),
                    )
                    .values(
                        knowledge_generation_id=generation_id,
                        knowledge_generation_until=now + KNOWLEDGE_GENERATION_LEASE,
                        knowledge_generation_failed=False,
                    )
                    .returning(InvestigationRow.id)
                )
                if reserved is None:
                    if session.scalar(select(revision).where(investigation)) != expected_revision:
                        raise KnowledgeChecksConflict("Saved checks changed before generation")
                    raise KnowledgeGenerationInProgress("A generation is already in progress")
        except SQLAlchemyError as exc:
            raise StorageError("Knowledge generation could not be reserved") from exc

        # Release the connection before making the model request.
        try:
            yield generation_id
        finally:
            try:
                with self._sessions.begin() as session:
                    session.execute(
                        update(InvestigationRow)
                        .where(
                            investigation, InvestigationRow.knowledge_generation_id == generation_id
                        )
                        .values(
                            knowledge_generation_id=None,
                            knowledge_generation_until=None,
                            knowledge_generation_failed=True,
                        )
                    )
            except SQLAlchemyError:
                logger.warning("Could not release the knowledge generation reservation")

    def save_knowledge_checks(
        self,
        investigation_id: UUID,
        checks: SavedKnowledgeChecks,
        *,
        expected_revision: int | None = None,
        generation_id: UUID | None = None,
    ) -> None:
        revision = InvestigationRow.knowledge_checks_revision
        statement = (
            update(InvestigationRow)
            .where(InvestigationRow.id == investigation_id)
            .values(
                knowledge_checks_payload=checks.model_dump(mode="json"),
                knowledge_checks_revision=revision + 1,
                knowledge_generation_failed=False,
            )
            .returning(InvestigationRow.id)
        )
        if expected_revision is not None:
            statement = statement.where(revision == expected_revision)
        if generation_id is not None:
            statement = statement.where(
                InvestigationRow.knowledge_generation_id == generation_id
            ).values(knowledge_generation_id=None, knowledge_generation_until=None)
        try:
            with self._sessions.begin() as session:
                updated = session.scalar(statement)
                if updated is None:
                    if expected_revision is not None or generation_id is not None:
                        raise KnowledgeChecksConflict(
                            "Generation no longer holds the saved revision"
                        )
                    raise StorageError("Investigation no longer exists")
                if checks.generation_usage is not None:
                    session.add(
                        KnowledgeCheckUsageRow(
                            investigation_id=investigation_id,
                            **_usage_values(checks.generation_usage),
                        )
                    )
        except SQLAlchemyError as exc:
            raise StorageError("Knowledge checks could not be saved") from exc

    def list_investigations(self, query: InvestigationQuery) -> InvestigationPage:
        # Project small fields only: evidence and full report JSON never enter the list response.
        statement = select(
            InvestigationRow.id,
            InvestigationRow.created_at,
            InvestigationRow.service,
            InvestigationRow.environment,
            InvestigationRow.duration_ms,
            InvestigationRow.configured_model,
            InvestigationRow.report_payload["analysis_status"].as_string().label("analysis_status"),
            InvestigationRow.report_payload["summary"].as_string().label("summary"),
        )
        if query.service is not None:
            statement = statement.where(InvestigationRow.service == query.service)
        if query.environment is not None:
            statement = statement.where(InvestigationRow.environment == query.environment)
        if query.created_from is not None:
            statement = statement.where(InvestigationRow.created_at >= query.created_from)
        if query.created_until is not None:
            statement = statement.where(InvestigationRow.created_at < query.created_until)
        if query.cursor is not None:
            cursor = HistoryCursor.decode(query.cursor)
            statement = statement.where(
                or_(
                    InvestigationRow.created_at < cursor.created_at,
                    and_(
                        InvestigationRow.created_at == cursor.created_at,
                        InvestigationRow.id < cursor.id,
                    ),
                )
            )
        statement = statement.order_by(
            InvestigationRow.created_at.desc(), InvestigationRow.id.desc()
        ).limit(query.limit + 1)
        try:
            with self._sessions() as session:
                rows = session.execute(statement).mappings().all()
                items = [
                    InvestigationSummary.model_validate(
                        {**row, "created_at": _utc(row["created_at"])}
                    )
                    for row in rows[: query.limit]
                ]
            next_cursor = None
            if len(rows) > query.limit:
                last = items[-1]
                next_cursor = HistoryCursor(created_at=last.created_at, id=last.id).encode()
            return InvestigationPage(items=items, next_cursor=next_cursor)
        except (SQLAlchemyError, ValidationError) as exc:
            raise StorageError("Investigation history could not be loaded") from exc


def _usage_values(usage: LLMUsage) -> dict[str, object]:
    return {
        "started_at": usage.started_at.astimezone(UTC),
        "estimated_cost_usd": usage.estimated_cost_usd,
        **(usage.tokens.model_dump() if usage.tokens is not None else {}),
    }


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
