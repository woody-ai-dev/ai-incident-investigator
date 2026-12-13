from pathlib import Path
from typing import Literal

from pydantic import ConfigDict

from ai_incident_investigator.knowledge.corpus import load_knowledge_document
from ai_incident_investigator.knowledge.documents import DocumentFormat, Sha256, SourceLocation
from ai_incident_investigator.knowledge.models import Identifier, KnowledgeModel
from ai_incident_investigator.knowledge.retrieval_chunks import prepare_document_chunks

PREVIEW_PAGE_SIZE = 12


class PreviewChunk(KnowledgeModel):
    model_config = ConfigDict(str_strip_whitespace=False)

    ordinal: int
    section: str
    content: str
    location: SourceLocation


class DocumentPreview(KnowledgeModel):
    id: Identifier
    title: str
    version: int
    format: DocumentFormat
    status: Literal["draft", "approved"]
    source_sha256: Sha256
    notes: tuple[str, ...]
    page: int
    page_count: int
    chunk_count: int
    chunks: tuple[PreviewChunk, ...]


def preview_document(root: Path, document_id: str, *, page: int) -> DocumentPreview:
    document = load_knowledge_document(root, document_id)
    chunks = prepare_document_chunks(document)
    page_count = (len(chunks) + PREVIEW_PAGE_SIZE - 1) // PREVIEW_PAGE_SIZE
    page = min(page, page_count)
    start = (page - 1) * PREVIEW_PAGE_SIZE
    return DocumentPreview(
        id=document.metadata.id,
        title=document.metadata.title,
        version=document.metadata.version,
        format=document.metadata.source_format,
        status=document.metadata.status,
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
