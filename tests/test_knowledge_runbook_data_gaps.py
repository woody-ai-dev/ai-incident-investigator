import json
from pathlib import Path

import pytest

from ai_incident_investigator.knowledge.applicability import applicable_hits
from ai_incident_investigator.knowledge.documents import KnowledgeMetadata
from ai_incident_investigator.knowledge.extraction import LocalDocumentExtractor
from ai_incident_investigator.knowledge.loader import load_corpus
from ai_incident_investigator.knowledge.passage_labels import (
    ContextDataset,
    PassageLabel,
    case_export_path,
    matching_chunk_ids,
)
from ai_incident_investigator.knowledge.recommendations import InvestigationExport
from ai_incident_investigator.knowledge.retrieval_chunks import prepare_document_chunks
from ai_incident_investigator.knowledge.retrieval_context import assemble_context
from ai_incident_investigator.knowledge.vector_index import SearchHit, SearchRequest
from ai_incident_investigator.llm.knowledge_recommender import (
    HISTORICAL_CHECK_CONDITION,
    build_input,
    instruction_choices,
    recommendation_schema,
    render_recommendations,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = PROJECT_ROOT / "evals/knowledge-recommendations.json"
GAP_GUIDANCE = "List observations missing from this export and recorded collection limitations."


@pytest.mark.parametrize(
    "case_id",
    ["simulated-timeout-retained-records", "simulated-timeout-source-unreachable"],
)
def test_export_scoped_guidance_survives_the_recommendation_pipeline(case_id: str) -> None:
    dataset = ContextDataset.model_validate_json(MANIFEST.read_bytes())
    case = next(item for item in dataset.cases if item.id == case_id)
    investigation = InvestigationExport.model_validate_json(
        case_export_path(MANIFEST, case).read_bytes()
    )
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
    document = LocalDocumentExtractor().extract(metadata, runbook.content.encode("utf-8"))
    chunks = prepare_document_chunks(document)
    label = PassageLabel(
        document_id="payment-timeout",
        section="What to inspect",
        text_contains=GAP_GUIDANCE,
    )
    matching_ids = set(matching_chunk_ids(label, chunks))
    assert matching_ids, "The corrected guidance must be present in prepared chunks"
    hits = tuple(SearchHit(chunk=chunk, score=1.0) for chunk in chunks if chunk.id in matching_ids)
    assembly = assemble_context(
        SearchRequest(
            text=case.query,
            service=investigation.request.service,
            environment=investigation.request.environment,
        ),
        applicable_hits(investigation, hits),
        include_drafts=True,
    )
    instructions = instruction_choices(assembly.context, investigation.report.source_collections)
    (index,) = [i for i, item in enumerate(instructions) if GAP_GUIDANCE in item.text]
    instruction = instructions[index]
    assert "List unavailable sources" not in instruction.text

    plan = recommendation_schema(
        [item.id for item in investigation.report.evidence], instructions
    ).model_validate(
        {
            "checks": [
                {
                    "instruction_index": index,
                    "reason": "The timeout log is relevant; the export reports collection gaps.",
                    "evidence_ids": ["log-1"],
                }
            ],
            "limitations": [],
        }
    )
    (check,) = render_recommendations(plan, instructions).checks
    assert check.action == HISTORICAL_CHECK_CONDITION + instruction.text
    assert check.knowledge_ids == (instruction.knowledge_id,)
    assert check.evidence_ids == ("log-1",)


@pytest.mark.parametrize("duration_ms", [0, 45, 60_000])
def test_explicit_source_unavailability_remains_scoped_input_data(duration_ms: int) -> None:
    path = (
        MANIFEST.parent
        / "fixtures/knowledge-recommendations/simulated-timeout-source-unreachable.json"
    )
    original = json.loads(path.read_bytes())
    metric_outcome = next(
        item for item in original["report"]["source_collections"] if item["source"] == "metric"
    )
    metric_outcome["duration_ms"] = duration_ms
    investigation = InvestigationExport.model_validate(original)
    request = investigation.request
    context = assemble_context(
        SearchRequest(
            text="metric collection error", service=request.service, environment=request.environment
        ),
        (),
        include_drafts=True,
    ).context
    data = json.loads(build_input(investigation, context))
    metric = next(item for item in data["source_collections"] if item["source"] == "metric")
    assert metric["status"] == "error"
    assert metric["duration_ms"] == duration_ms
    assert metric["issues"] == [
        "The configured Prometheus endpoint was unavailable during this collection attempt."
    ]
    assert data["missing_data"] == investigation.report.missing_data
    assert data["collection_context"] == {
        "attempt_timestamps": "not_recorded_in_source_collections",
        "duration_ms_meaning": "elapsed_collection_duration",
        "incident_window_meaning": "requested_telemetry_window",
        "incident_availability_from_outcomes": "not_established",
    }
    assert data["evidence_context"][0]["time_scope"] == "within_window"
