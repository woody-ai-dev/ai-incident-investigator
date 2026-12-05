import json
from hashlib import sha256
from pathlib import Path

import pytest

from ai_incident_investigator.knowledge.applicability import applicable_hits
from ai_incident_investigator.knowledge.corpus import load_knowledge_corpus
from ai_incident_investigator.knowledge.documents import KnowledgeDocument
from ai_incident_investigator.knowledge.passage_labels import (
    ContextDataset,
    case_export_path,
    matching_chunk_ids,
)
from ai_incident_investigator.knowledge.recommendations import InvestigationExport
from ai_incident_investigator.knowledge.retrieval_chunks import prepare_corpus_chunks
from ai_incident_investigator.knowledge.retrieval_context import ContextPolicy, assemble_context
from ai_incident_investigator.knowledge.vector_index import SearchHit, SearchRequest
from ai_incident_investigator.llm.knowledge_recommender import build_input

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REVIEW = json.loads((PROJECT_ROOT / "knowledge/corpus-review.json").read_bytes())
REVIEWED = {item["id"]: item for item in REVIEW["reviewed_documents"]}
MANIFESTS = (
    PROJECT_ROOT / "evals/knowledge-recommendations.json",
    PROJECT_ROOT / "evals/knowledge-recommendations-validation.json",
)
POSITIVE_CASES = [
    pytest.param(manifest, case.id, id=case.id)
    for manifest in MANIFESTS
    for case in ContextDataset.model_validate_json(manifest.read_bytes()).cases
    if case.expected_status == "completed"
]


@pytest.fixture(scope="module")
def approved_corpus() -> tuple[KnowledgeDocument, ...]:
    # The default path must work with base Markdown dependencies only.
    return load_knowledge_corpus(PROJECT_ROOT)


def test_default_corpus_contains_only_the_explicitly_reviewed_documents(
    approved_corpus: tuple[KnowledgeDocument, ...],
) -> None:
    assert {document.metadata.id for document in approved_corpus} == set(REVIEWED)
    assert len(REVIEWED) == len(REVIEW["reviewed_documents"])
    assert REVIEWED
    assert all(document.metadata.status == "approved" for document in approved_corpus)
    assert all(document.metadata.document_type == "runbook" for document in approved_corpus)


@pytest.mark.parametrize("document_id", REVIEWED)
def test_approval_is_bound_to_reviewed_content_and_metadata(
    document_id: str, approved_corpus: tuple[KnowledgeDocument, ...]
) -> None:
    document = next(item for item in approved_corpus if item.metadata.id == document_id)
    entry = REVIEWED[document_id]
    metadata = document.metadata
    assert metadata.version == entry["version"]
    assert metadata.file == entry["file"]
    assert metadata.owner == REVIEW["owner"]
    assert metadata.reviewed_by == REVIEW["reviewer"]
    assert metadata.service == REVIEW["service"]
    assert metadata.environment == REVIEW["environment"]
    assert document.source_sha256 == entry["source_sha256"]
    assert sha256((PROJECT_ROOT / metadata.file).read_bytes()).hexdigest() == entry["source_sha256"]
    assert metadata.model_dump(mode="json") == entry["metadata"]


@pytest.mark.parametrize(("manifest", "case_id"), POSITIVE_CASES)
def test_positive_eval_cases_have_labeled_guidance_in_approved_context(
    manifest: Path, case_id: str, approved_corpus: tuple[KnowledgeDocument, ...]
) -> None:
    dataset = ContextDataset.model_validate_json(manifest.read_bytes())
    case = next(item for item in dataset.cases if item.id == case_id)
    investigation = InvestigationExport.model_validate_json(
        case_export_path(manifest, case).read_bytes()
    )
    chunks = prepare_corpus_chunks(approved_corpus)
    hits = tuple(SearchHit(chunk=chunk, score=1.0) for chunk in chunks)
    assembly = assemble_context(
        SearchRequest(
            text=case.query,
            service=investigation.request.service,
            environment=investigation.request.environment,
            limit=20,
        ),
        applicable_hits(investigation, hits),
        policy=ContextPolicy(max_chunks=20, max_bytes=24000),
    )
    context = assembly.context
    assert context.mode == "approved"
    assert context.chunks
    for label in case.expected_context:
        assert matching_chunk_ids(label, tuple(hit.chunk for hit in context.chunks))
    payload = json.loads(build_input(investigation, context))
    assert payload["knowledge_context"]["mode"] == "approved"
