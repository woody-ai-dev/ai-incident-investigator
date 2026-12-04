import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from ai_incident_investigator.investigations.evidence_context import (
    EvidenceTimeScope,
    evidence_time_scope,
)
from ai_incident_investigator.investigations.reports import CollectionStatus, EvidenceSource
from ai_incident_investigator.knowledge.applicability import applicable_hits
from ai_incident_investigator.knowledge.documents import KnowledgeMetadata
from ai_incident_investigator.knowledge.extraction import LocalDocumentExtractor
from ai_incident_investigator.knowledge.loader import load_corpus
from ai_incident_investigator.knowledge.passage_labels import (
    ContextCase,
    ContextDataset,
    case_export_path,
    matching_chunk_ids,
)
from ai_incident_investigator.knowledge.recommendations import InvestigationExport
from ai_incident_investigator.knowledge.retrieval_chunks import prepare_document_chunks
from ai_incident_investigator.knowledge.retrieval_context import assemble_context
from ai_incident_investigator.knowledge.vector_index import SearchHit, SearchRequest
from ai_incident_investigator.llm.knowledge_recommender import (
    build_input,
    instruction_choices,
    recommendation_schema,
)
from scripts.run_knowledge_baseline import read_inputs

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = PROJECT_ROOT / "evals" / "knowledge-recommendations-validation.json"
DATASET = ContextDataset.model_validate_json(MANIFEST.read_bytes())


def load_export(case: ContextCase) -> InvestigationExport:
    return InvestigationExport.model_validate_json(case_export_path(MANIFEST, case).read_bytes())


@pytest.fixture(scope="module")
def runbook_hits() -> tuple[SearchHit, ...]:
    hits: list[SearchHit] = []
    extractor = LocalDocumentExtractor()
    for runbook in load_corpus(PROJECT_ROOT / "runbooks"):
        metadata = KnowledgeMetadata.model_validate(
            {
                **runbook.metadata.model_dump(),
                "document_type": "runbook",
                "file": f"runbooks/{runbook.metadata.file}",
            }
        )
        document = extractor.extract(metadata, runbook.content.encode("utf-8"))
        hits.extend(
            SearchHit(chunk=chunk, score=1.0) for chunk in prepare_document_chunks(document)
        )
    return tuple(hits)


def test_validation_manifest_is_accepted_by_existing_runner() -> None:
    manifest_bytes, inputs = read_inputs(MANIFEST)
    assert manifest_bytes == MANIFEST.read_bytes()
    assert [case for case, _ in inputs] == list(DATASET.cases)
    for case, export_bytes in inputs:
        assert export_bytes == case_export_path(MANIFEST, case).read_bytes()


@pytest.mark.parametrize("case", DATASET.cases, ids=lambda case: case.id)
def test_validation_exports_preserve_observations_in_model_input(case: ContextCase) -> None:
    investigation = load_export(case)
    context = assemble_context(
        SearchRequest(
            text=case.query,
            service=investigation.request.service,
            environment=investigation.request.environment,
        ),
        (),
        include_drafts=True,
    ).context
    data = json.loads(build_input(investigation, context))
    assert data["evidence"] == [
        item.model_dump(mode="json") for item in investigation.report.evidence
    ]
    assert data["source_collections"] == [
        item.model_dump(mode="json") for item in investigation.report.source_collections or ()
    ]
    assert data["missing_data"] == investigation.report.missing_data
    assert "expected_context" not in data
    assert "review_questions" not in data
    assert investigation.report.findings == []
    assert investigation.report.hypotheses == []
    assert investigation.report.recommended_checks == []


@pytest.mark.parametrize("case", DATASET.cases, ids=lambda case: case.id)
def test_labeled_passages_exist_and_are_applicable(
    case: ContextCase, runbook_hits: tuple[SearchHit, ...]
) -> None:
    investigation = load_export(case)
    accepted = applicable_hits(investigation, runbook_hits)
    assert {hit.chunk.document.id for hit in accepted} == {
        label.document_id for label in case.expected_context
    }
    chunks = tuple(hit.chunk for hit in accepted)
    for label in case.expected_context:
        assert matching_chunk_ids(label, chunks), f"Missing or inapplicable passage: {label}"


@pytest.mark.parametrize(
    ("case_id", "metric_id", "kind"),
    [
        ("heap-summary-without-baseline", "metric-jvm-heap", "jvm_heap_usage"),
        ("http-504-counter-only", "metric-http-504-counter", "cumulative_http_counter"),
    ],
)
def test_metric_only_cases_use_registered_interpretation_limits(
    case_id: str, metric_id: str, kind: str, runbook_hits: tuple[SearchHit, ...]
) -> None:
    case = next(item for item in DATASET.cases if item.id == case_id)
    investigation = load_export(case)
    (observation,) = investigation.report.evidence
    assert observation.source == EvidenceSource.METRIC
    assert observation.id == metric_id
    assert (
        evidence_time_scope(investigation.request, observation) == EvidenceTimeScope.WITHIN_WINDOW
    )
    context = assemble_context(
        SearchRequest(text=case.query, service="order-service", environment="local"),
        (),
        include_drafts=True,
    ).context
    (limits,) = json.loads(build_input(investigation, context))["evidence_context"]
    assert limits["metric_interpretation"]["kind"] == kind
    assert limits["metric_interpretation"]["limitations"]

    # Applicability must depend on the observed metric, not the scenario query.
    without_metric = investigation.model_copy(
        update={
            "report": investigation.report.model_copy(
                update={"evidence": [], "source_collections": None}
            )
        }
    )
    assert applicable_hits(without_metric, runbook_hits) == ()


def test_empty_result_and_later_down_keep_distinct_time_and_citation_scopes(
    runbook_hits: tuple[SearchHit, ...],
) -> None:
    case = next(item for item in DATASET.cases if item.id == "empty-metrics-and-late-health")
    investigation = load_export(case)
    (snapshot,) = investigation.report.evidence
    assert snapshot.source == EvidenceSource.ACTUATOR
    assert "status=DOWN" in snapshot.summary
    assert evidence_time_scope(investigation.request, snapshot) == EvidenceTimeScope.AFTER_WINDOW
    outcomes = {item.source: item for item in investigation.report.source_collections or ()}
    assert outcomes[EvidenceSource.METRIC].status == CollectionStatus.EMPTY
    assert outcomes[EvidenceSource.METRIC].evidence_count == 0
    assert outcomes[EvidenceSource.ACTUATOR].status == CollectionStatus.COLLECTED

    label = next(item for item in case.expected_context if item.section == "Suggested next checks")
    labeled_ids = matching_chunk_ids(label, tuple(hit.chunk for hit in runbook_hits))
    hits = tuple(hit for hit in runbook_hits if hit.chunk.id in labeled_ids)
    context = assemble_context(
        SearchRequest(text=case.query, service="order-service", environment="local"),
        applicable_hits(investigation, hits),
        include_drafts=True,
    ).context
    (instruction,) = instruction_choices(context, investigation.report.source_collections)
    assert instruction.text.startswith("For an empty result,")
    assert instruction.allow_evidence_ids is False
    assert instruction_choices(context, None) == ()
    schema = recommendation_schema([snapshot.id], (instruction,))
    plan = schema.model_validate(
        {
            "checks": [
                {
                    "instruction_index": 0,
                    "reason": "The metric query returned no samples.",
                    "evidence_ids": [],
                }
            ],
            "limitations": [],
        }
    )
    invalid = plan.model_dump(mode="json")
    invalid["checks"][0]["evidence_ids"] = [snapshot.id]
    with pytest.raises(ValidationError):
        schema.model_validate(invalid)

    without_outcomes = investigation.model_copy(
        update={"report": investigation.report.model_copy(update={"source_collections": None})}
    )
    assert applicable_hits(without_outcomes, runbook_hits) == ()
