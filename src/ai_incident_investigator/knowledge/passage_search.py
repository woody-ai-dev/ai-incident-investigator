from pathlib import Path

from openai import OpenAI
from pydantic import ConfigDict, SecretStr

from ai_incident_investigator.knowledge.applicability import applicable_document_ids
from ai_incident_investigator.knowledge.corpus import load_knowledge_corpus
from ai_incident_investigator.knowledge.documents import SourceLocation
from ai_incident_investigator.knowledge.embeddings import OpenAIEmbedder
from ai_incident_investigator.knowledge.index_status import connect_to_knowledge_index
from ai_incident_investigator.knowledge.models import Identifier, KnowledgeModel, NonEmptyText
from ai_incident_investigator.knowledge.recommendations import (
    DEFAULT_RECOMMENDATION_CONTEXT_POLICY,
    InvestigationExport,
)
from ai_incident_investigator.knowledge.retrieval_chunks import prepare_corpus_chunks
from ai_incident_investigator.knowledge.retrieval_context import ChunkId, assemble_context
from ai_incident_investigator.knowledge.vector_index import QdrantKnowledgeIndex, SearchRequest


class PassageSearchDisabled(RuntimeError):
    """Query embeddings are disabled for HTTP requests."""


class KnowledgePassage(KnowledgeModel):
    model_config = ConfigDict(str_strip_whitespace=False)

    id: ChunkId
    document_id: Identifier
    title: NonEmptyText
    version: int
    section: str
    content: str
    location: SourceLocation


def find_investigation_passages(
    root: Path,
    investigation: InvestigationExport,
    request: SearchRequest,
    api_key: SecretStr | None,
) -> tuple[KnowledgePassage, ...]:
    documents = load_knowledge_corpus(root)
    applicable = applicable_document_ids(
        investigation,
        (
            document.metadata
            for document in documents
            if document.metadata.service == request.service
            and document.metadata.environment == request.environment
        ),
    )
    if not applicable:
        return ()
    if api_key is None:
        raise PassageSearchDisabled("Enable LLM_ENABLED to search knowledge passages.")

    chunks = prepare_corpus_chunks(documents)
    with (
        connect_to_knowledge_index() as connection,
        OpenAI(
            api_key=api_key.get_secret_value(),
            base_url="https://api.openai.com/v1",
            timeout=20.0,
            max_retries=0,
        ) as provider,
    ):
        index = QdrantKnowledgeIndex(connection, OpenAIEmbedder(provider))
        hits = index.search(chunks, request, document_ids=applicable)

    assembly = assemble_context(request, hits, policy=DEFAULT_RECOMMENDATION_CONTEXT_POLICY)
    return tuple(
        KnowledgePassage(
            id=hit.chunk.id,
            document_id=hit.chunk.document.id,
            title=hit.chunk.document.title,
            version=hit.chunk.document.version,
            section=hit.chunk.section,
            content=hit.chunk.content,
            location=hit.chunk.source.location,
        )
        for hit in assembly.context.chunks
    )
