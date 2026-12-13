from pathlib import Path
from typing import Literal

from pydantic import ConfigDict

from ai_incident_investigator.knowledge.corpus import (
    DraftReviewConflict,
    load_knowledge_document_for_preview,
)
from ai_incident_investigator.knowledge.documents import (
    DocumentFormat,
    DocumentType,
    Sha256,
    SourceLocation,
)
from ai_incident_investigator.knowledge.models import (
    ApplicabilityRule,
    Identifier,
    InstructionCondition,
    KnowledgeModel,
    NonEmptyText,
)
from ai_incident_investigator.knowledge.retrieval_chunks import prepare_document_chunks

PREVIEW_PAGE_SIZE = 12


class PreviewChunk(KnowledgeModel):
    model_config = ConfigDict(str_strip_whitespace=False)

    ordinal: int
    section: str
    content: str
    location: SourceLocation


class DraftReview(KnowledgeModel):
    fingerprint: Sha256
    document_type: DocumentType
    owner: NonEmptyText
    service: Identifier
    environment: Identifier
    applicability: tuple[ApplicabilityRule, ...] | None
    instruction_conditions: tuple[InstructionCondition, ...] | None


class DocumentPreview(KnowledgeModel):
    id: Identifier
    title: str
    version: int
    format: DocumentFormat
    status: Literal["draft", "approved"]
    source_sha256: Sha256
    reviewed_by: NonEmptyText | None
    review: DraftReview | None
    notes: tuple[str, ...]
    page: int
    page_count: int
    chunk_count: int
    chunks: tuple[PreviewChunk, ...]


def preview_document(
    root: Path, document_id: str, *, page: int, expected_fingerprint: str | None = None
) -> DocumentPreview:
    document, can_approve = load_knowledge_document_for_preview(root, document_id)
    metadata = document.metadata
    review = (
        DraftReview(
            fingerprint=metadata.review_fingerprint(document.source_sha256),
            document_type=metadata.document_type,
            owner=metadata.owner,
            service=metadata.service,
            environment=metadata.environment,
            applicability=metadata.applicability,
            instruction_conditions=metadata.instruction_conditions,
        )
        if can_approve
        else None
    )
    if expected_fingerprint is not None and (
        review is None or review.fingerprint != expected_fingerprint
    ):
        raise DraftReviewConflict(f"Draft preview no longer matches {document_id}")

    chunks = prepare_document_chunks(document)
    page_count = (len(chunks) + PREVIEW_PAGE_SIZE - 1) // PREVIEW_PAGE_SIZE
    page = min(page, page_count)
    start = (page - 1) * PREVIEW_PAGE_SIZE
    return DocumentPreview(
        id=metadata.id,
        title=metadata.title,
        version=metadata.version,
        format=metadata.source_format,
        status=metadata.status,
        reviewed_by=metadata.reviewed_by,
        review=review,
        source_sha256=document.source_sha256,
        notes=document.notes,
        page=page,
        page_count=page_count,
        chunk_count=len(chunks),
        chunks=tuple(
            PreviewChunk(
                ordinal=chunk.ordinal,
                section=chunk.section,
                content=chunk.content,
                location=chunk.source.location,
            )
            for chunk in chunks[start : start + PREVIEW_PAGE_SIZE]
        ),
    )
