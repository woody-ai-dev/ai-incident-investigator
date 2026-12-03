from pathlib import Path

import pytest

from ai_incident_investigator.knowledge.documents import KnowledgeDocument, KnowledgeMetadata
from ai_incident_investigator.knowledge.extraction import LocalDocumentExtractor
from ai_incident_investigator.knowledge.loader import load_corpus
from ai_incident_investigator.knowledge.retrieval_chunks import (
    ChunkingPolicy,
    prepare_document_chunks,
)
from ai_incident_investigator.knowledge.retrieval_context import assemble_context
from ai_incident_investigator.knowledge.vector_index import SearchHit, SearchRequest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CAPABILITY = "The local demo implementation includes a payment-gateway simulator."
CONFIGURATION_LIMIT = (
    "Those settings remain unverified unless separate, timestamped configuration "
    "observations are supplied for the incident."
)


@pytest.fixture
def payment_document() -> KnowledgeDocument:
    runbook = next(
        item
        for item in load_corpus(PROJECT_ROOT / "runbooks")
        if item.metadata.id == "payment-timeout"
    )
    metadata = KnowledgeMetadata.model_validate(
        {
            **runbook.metadata.model_dump(),
            "document_type": "runbook",
            "file": f"runbooks/{runbook.metadata.file}",
        }
    )
    return LocalDocumentExtractor().extract(metadata, runbook.content.encode("utf-8"))


@pytest.mark.parametrize("max_characters", [512, 2000])
def test_simulator_capability_and_its_limits_reach_the_same_context_chunk(
    max_characters: int, payment_document: KnowledgeDocument
) -> None:
    chunks = prepare_document_chunks(
        payment_document, policy=ChunkingPolicy(max_characters=max_characters)
    )
    (chunk,) = [item for item in chunks if CAPABILITY in " ".join(item.content.split())]
    assert chunk.section == "Evidence boundaries"
    assert chunk.has_matching_id()

    context = assemble_context(
        SearchRequest(
            text="simulated payment timeout",
            service=payment_document.metadata.service,
            environment=payment_document.metadata.environment,
        ),
        (SearchHit(chunk=chunk, score=1.0),),
        include_drafts=True,
    ).context
    (hit,) = context.chunks
    text = " ".join(hit.chunk.content.split())
    assert CAPABILITY in text
    assert (
        "A log marked simulated identifies the recorded event, not the incident-era "
        "gateway implementation or active failure-mode settings."
    ) in text
    assert CONFIGURATION_LIMIT in text
    assert "A simulated timeout does not establish external-provider contact or failure." in text
    assert hit.chunk.document == payment_document.metadata
