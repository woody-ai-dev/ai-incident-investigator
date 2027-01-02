import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from pydantic import Field, ValidationError, field_validator

from ai_incident_investigator.dependencies import (
    get_actuator_collector,
    get_analysis_configuration,
    get_analyzer,
    get_investigation_store,
    get_metrics_collector,
)
from ai_incident_investigator.investigations.analysis import Analyzer
from ai_incident_investigator.investigations.history import InvestigationPage, InvestigationQuery
from ai_incident_investigator.investigations.ports import (
    InvestigationStore,
    KnowledgeChecksConflict,
    KnowledgeGenerationInProgress,
    StorageError,
)
from ai_incident_investigator.investigations.records import StoredInvestigation
from ai_incident_investigator.investigations.reports import InvestigationReport
from ai_incident_investigator.investigations.schemas import InvestigationRequest
from ai_incident_investigator.investigations.workflow import (
    AnalysisConfiguration,
    execute_investigation,
)
from ai_incident_investigator.knowledge.applicability import applicable_document_ids
from ai_incident_investigator.knowledge.corpus import load_knowledge_metadata
from ai_incident_investigator.knowledge.embeddings import EmbeddingError
from ai_incident_investigator.knowledge.index_status import IndexStatusUnavailable
from ai_incident_investigator.knowledge.loader import CorpusError
from ai_incident_investigator.knowledge.models import Identifier, KnowledgeModel, NonEmptyText
from ai_incident_investigator.knowledge.passage_search import (
    PassageSearchDisabled,
    find_investigation_passages,
)
from ai_incident_investigator.knowledge.recommendations import (
    DEFAULT_RECOMMENDATION_LIMIT,
    InvestigationExport,
    KnowledgePassage,
    KnowledgeRecommendations,
    SavedKnowledgeChecks,
)
from ai_incident_investigator.knowledge.retrieval_chunks import ChunkingError
from ai_incident_investigator.knowledge.retrieval_context import ChunkId, ContextError
from ai_incident_investigator.knowledge.saved_checks import (
    SelectedPassagesUnavailable,
    generate_saved_knowledge_checks,
)
from ai_incident_investigator.knowledge.vector_index import KnowledgeIndexError, SearchRequest
from ai_incident_investigator.llm.knowledge_recommender import RecommendationError
from ai_incident_investigator.settings import Settings, get_settings
from ai_incident_investigator.sources.context import ActuatorCollector
from ai_incident_investigator.sources.metrics import MetricsCollector

router = APIRouter(prefix="/investigations", tags=["investigations"])
logger = logging.getLogger(__name__)
CHECKS_CHANGED = "Saved suggested checks changed. Check the saved result before generating again."


class ApplicableKnowledgeDocument(KnowledgeModel):
    id: Identifier
    title: NonEmptyText
    version: int


class KnowledgePassageQuery(KnowledgeModel):
    query: Annotated[str, Field(min_length=1, max_length=4000)]


class KnowledgeCheckRequest(KnowledgeModel):
    passage_ids: Annotated[tuple[ChunkId, ...], Field(min_length=1, max_length=20)]

    @field_validator("passage_ids")
    @classmethod
    def unique_passages(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("Passage IDs must be unique")
        return value


@router.post(
    "",
    response_model=InvestigationReport,
    status_code=status.HTTP_200_OK,
    summary="Investigate a service incident",
)
def create_investigation(
    request: InvestigationRequest,
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    metrics_collector: Annotated[MetricsCollector | None, Depends(get_metrics_collector)],
    actuator_collector: Annotated[
        ActuatorCollector | None,
        Depends(get_actuator_collector),
    ],
    analyzer: Annotated[Analyzer | None, Depends(get_analyzer)],
    store: Annotated[InvestigationStore | None, Depends(get_investigation_store)],
    analysis_configuration: Annotated[AnalysisConfiguration, Depends(get_analysis_configuration)],
) -> InvestigationReport:
    try:
        execution = execute_investigation(
            request,
            log_path=settings.log_path,
            metrics_collector=metrics_collector,
            actuator_collector=actuator_collector,
            analyzer=analyzer,
            store=store,
            analysis_configuration=analysis_configuration,
        )
    except StorageError as exc:
        logger.warning("Investigation storage failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Investigation could not be saved") from None
    if execution.investigation_id is not None:
        response.headers["X-Investigation-ID"] = str(execution.investigation_id)
    return execution.report


@router.get("", response_model=InvestigationPage, summary="List saved investigations")
def list_investigations(
    query: Annotated[InvestigationQuery, Query()],
    store: Annotated[InvestigationStore | None, Depends(get_investigation_store)],
) -> InvestigationPage:
    if store is None:
        raise HTTPException(status_code=503, detail="Investigation storage is not configured")
    try:
        return store.list_investigations(query)
    except StorageError as exc:
        logger.warning("Investigation history failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503, detail="Investigation storage is unavailable"
        ) from None


@router.get(
    "/{investigation_id}",
    response_model=StoredInvestigation,
    summary="Get a saved investigation",
)
def get_investigation(
    investigation_id: UUID,
    store: Annotated[InvestigationStore | None, Depends(get_investigation_store)],
) -> StoredInvestigation:
    if store is None:
        raise HTTPException(status_code=503, detail="Investigation storage is not configured")
    try:
        record = store.get(investigation_id)
    except StorageError as exc:
        logger.warning("Investigation storage failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503, detail="Investigation storage is unavailable"
        ) from None
    if record is None:
        raise HTTPException(status_code=404, detail="Investigation not found")
    return record


def _export_saved_investigation(record: StoredInvestigation) -> InvestigationExport:
    try:
        return InvestigationExport(
            schema_version=record.schema_version, request=record.request, report=record.report
        )
    except ValidationError:
        raise HTTPException(
            status_code=422, detail="The saved observations do not match the investigation scope."
        ) from None


@router.get(
    "/{investigation_id}/knowledge-documents",
    summary="List applicable knowledge for a saved investigation",
)
def get_investigation_knowledge(
    record: Annotated[StoredInvestigation, Depends(get_investigation)],
    settings: Annotated[Settings, Depends(get_settings)],
    response: Response,
) -> tuple[ApplicableKnowledgeDocument, ...]:
    if settings.knowledge_root is None:
        raise HTTPException(status_code=503, detail="Knowledge library is not configured.")
    investigation = _export_saved_investigation(record)
    try:
        scoped = tuple(
            document
            for document in load_knowledge_metadata(settings.knowledge_root)
            if document.status == "approved"
            and document.service == record.request.service
            and document.environment == record.request.environment
        )
    except CorpusError:
        raise HTTPException(status_code=503, detail="Knowledge catalog is unavailable.") from None

    applicable = applicable_document_ids(investigation, scoped)
    response.headers["Cache-Control"] = "no-store"
    return tuple(
        ApplicableKnowledgeDocument(id=document.id, title=document.title, version=document.version)
        for document in scoped
        if document.id in applicable
    )


@router.post(
    "/{investigation_id}/knowledge-passages/search",
    summary="Search approved knowledge passages for a saved investigation",
)
def search_investigation_knowledge(
    body: KnowledgePassageQuery,
    request: Request,
    record: Annotated[StoredInvestigation, Depends(get_investigation)],
    settings: Annotated[Settings, Depends(get_settings)],
    response: Response,
) -> tuple[KnowledgePassage, ...]:
    if request.headers.get("X-Requested-With") != "XMLHttpRequest":
        raise HTTPException(status_code=403, detail="Search requires X-Requested-With.")
    if settings.knowledge_root is None:
        raise HTTPException(status_code=503, detail="Knowledge library is not configured.")
    investigation = _export_saved_investigation(record)
    try:
        search = SearchRequest(
            text=body.query,
            service=record.request.service,
            environment=record.request.environment,
            limit=DEFAULT_RECOMMENDATION_LIMIT,
        )
    except ValidationError:
        raise HTTPException(status_code=422, detail="The saved search scope is invalid.") from None
    try:
        passages = find_investigation_passages(
            settings.knowledge_root,
            investigation,
            search,
            settings.openai_api_key if settings.llm_enabled else None,
        )
    except PassageSearchDisabled as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except IndexStatusUnavailable:
        raise HTTPException(
            status_code=503, detail="Knowledge search requires the retrieval extra and Qdrant."
        ) from None
    except KnowledgeIndexError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except EmbeddingError:
        raise HTTPException(status_code=502, detail="Could not embed the search query.") from None
    except (CorpusError, ChunkingError, ContextError):
        raise HTTPException(
            status_code=503, detail="Could not prepare the approved knowledge for search."
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return passages


@router.post(
    "/{investigation_id}/knowledge-checks",
    summary="Generate cited checks from selected knowledge passages",
)
def suggest_investigation_knowledge_checks(
    body: KnowledgeCheckRequest,
    request: Request,
    record: Annotated[StoredInvestigation, Depends(get_investigation)],
    settings: Annotated[Settings, Depends(get_settings)],
    store: Annotated[InvestigationStore | None, Depends(get_investigation_store)],
    response: Response,
    if_match: Annotated[str | None, Header(description="The ETag of the saved checks.")] = None,
) -> KnowledgeRecommendations:
    if request.headers.get("X-Requested-With") != "XMLHttpRequest":
        raise HTTPException(status_code=403, detail="Generation requires X-Requested-With.")
    if settings.knowledge_root is None:
        raise HTTPException(status_code=503, detail="Knowledge library is not configured.")
    if not settings.llm_enabled or settings.openai_api_key is None:
        raise HTTPException(status_code=503, detail="Enable LLM_ENABLED to generate checks.")
    if store is None:
        raise HTTPException(status_code=503, detail="Investigation storage is not configured.")

    investigation = _export_saved_investigation(record)
    try:
        current = store.get_knowledge_checks(record.id)
    except StorageError:
        raise HTTPException(
            status_code=503, detail="Saved suggested checks could not be loaded."
        ) from None
    if if_match is not None and if_match != f'"{current.revision}"':
        raise HTTPException(status_code=412, detail=CHECKS_CHANGED)
    try:
        with store.reserve_knowledge_generation(record.id, current.revision) as generation_id:
            result = generate_saved_knowledge_checks(
                settings.knowledge_root,
                investigation,
                body.passage_ids,
                api_key=settings.openai_api_key,
                model=settings.openai_model,
            )
            store.save_knowledge_checks(
                record.id, result, expected_revision=current.revision, generation_id=generation_id
            )
    except KnowledgeGenerationInProgress:
        raise HTTPException(
            status_code=409,
            detail="Suggested checks are already being generated. Check the saved result shortly.",
        ) from None
    except KnowledgeChecksConflict:
        raise HTTPException(status_code=412, detail=CHECKS_CHANGED) from None
    except SelectedPassagesUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except RecommendationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except (CorpusError, ChunkingError, ValidationError):
        raise HTTPException(
            status_code=503, detail="Could not prepare the approved knowledge for generation."
        ) from None
    except StorageError:
        raise HTTPException(
            status_code=503, detail="Storage for suggested check generation is unavailable."
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return result.recommendations


@router.get("/{investigation_id}/knowledge-checks", summary="Get the latest saved suggested checks")
def get_saved_knowledge_checks(
    record: Annotated[StoredInvestigation, Depends(get_investigation)],
    store: Annotated[InvestigationStore | None, Depends(get_investigation_store)],
    response: Response,
) -> SavedKnowledgeChecks | None:
    if store is None:
        raise HTTPException(status_code=503, detail="Investigation storage is not configured.")
    try:
        result = store.get_knowledge_checks(record.id)
    except StorageError:
        raise HTTPException(
            status_code=503, detail="Saved suggested checks could not be loaded."
        ) from None
    response.headers["Cache-Control"] = "no-store"
    response.headers["ETag"] = f'"{result.revision}"'
    response.headers["X-Knowledge-Generation-In-Progress"] = (
        "true" if result.generation_in_progress else "false"
    )
    response.headers["X-Knowledge-Generation-Status"] = result.generation_status
    return result.snapshot
