from pathlib import Path

from openai import OpenAI
from pydantic import SecretStr

from ai_incident_investigator.knowledge.applicability import applicable_document_ids
from ai_incident_investigator.knowledge.corpus import load_knowledge_corpus
from ai_incident_investigator.knowledge.recommendations import (
    DEFAULT_RECOMMENDATION_CONTEXT_POLICY,
    InvestigationExport,
    KnowledgePassage,
    SavedKnowledgeChecks,
)
from ai_incident_investigator.knowledge.retrieval_chunks import prepare_corpus_chunks
from ai_incident_investigator.knowledge.retrieval_context import KnowledgeContext
from ai_incident_investigator.knowledge.vector_index import SearchHit
from ai_incident_investigator.llm.knowledge_recommender import OpenAIKnowledgeRecommender


class SelectedPassagesUnavailable(RuntimeError):
    """The selected passages no longer form a usable approved context."""


def generate_saved_knowledge_checks(
    root: Path,
    investigation: InvestigationExport,
    passage_ids: tuple[str, ...],
    *,
    api_key: SecretStr,
    model: str,
) -> SavedKnowledgeChecks:
    request = investigation.request
    scoped_documents = tuple(
        document
        for document in load_knowledge_corpus(root)
        if document.metadata.service == request.service
        and document.metadata.environment == request.environment
    )
    applicable_ids = applicable_document_ids(
        investigation, (document.metadata for document in scoped_documents)
    )
    applicable_documents = tuple(
        document for document in scoped_documents if document.metadata.id in applicable_ids
    )
    chunks = {chunk.id: chunk for chunk in prepare_corpus_chunks(applicable_documents)}
    if any(passage_id not in chunks for passage_id in passage_ids):
        raise SelectedPassagesUnavailable(
            "One or more passages are no longer available. Search passages again."
        )

    context = KnowledgeContext(
        mode="approved",
        service=request.service,
        environment=request.environment,
        chunks=tuple(SearchHit(chunk=chunks[passage_id], score=0.0) for passage_id in passage_ids),
    )
    if context.payload_bytes > DEFAULT_RECOMMENDATION_CONTEXT_POLICY.max_bytes:
        raise SelectedPassagesUnavailable("The selected passages exceed the context size limit.")

    with OpenAI(
        api_key=api_key.get_secret_value(),
        base_url="https://api.openai.com/v1",
        timeout=20.0,
        max_retries=0,
    ) as provider:
        result = OpenAIKnowledgeRecommender(provider, model).recommend(investigation, context)
    cited = {
        passage_id for check in result.recommendations.checks for passage_id in check.knowledge_ids
    }
    passages = tuple(KnowledgePassage.from_chunk(hit.chunk) for hit in context.chunks)
    return SavedKnowledgeChecks(
        configured_model=model,
        recommendations=result.recommendations,
        generation_usage=result.usage,
        passages=tuple(passage for passage in passages if passage.id in cited),
        input_passages=tuple(passage.source() for passage in passages),
    )
