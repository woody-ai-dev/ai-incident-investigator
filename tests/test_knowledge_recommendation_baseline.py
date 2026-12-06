import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from ai_incident_investigator.investigations.evidence_context import evidence_time_scope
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
    HISTORICAL_CHECK_CONDITION,
    build_input,
    instruction_choices,
    recommendation_schema,
    render_recommendations,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = PROJECT_ROOT / "evals" / "knowledge-recommendations.json"
DATASET = ContextDataset.model_validate_json(MANIFEST.read_bytes())


def load_export(case: ContextCase) -> InvestigationExport:
    return InvestigationExport.model_validate_json(case_export_path(MANIFEST, case).read_bytes())


@pytest.mark.parametrize("case", DATASET.cases, ids=lambda case: case.id)
def test_baseline_export_matches_cli_contract(case: ContextCase) -> None:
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
    assert data["missing_data"] == investigation.report.missing_data


@pytest.mark.parametrize(
    ("case_id", "observation_id", "reported_fact", "time_scope"),
    [
        (
            "simulated-timeout-recorded-config",
            "log-configuration",
            "payment_gateway_mode=simulated",
            "within_window",
        ),
        (
            "simulated-timeout-retained-records",
            "log-archive",
            "request-duration records",
            "after_window",
        ),
    ],
)
def test_control_cases_supply_independent_records_with_explicit_time_scopes(
    case_id: str, observation_id: str, reported_fact: str, time_scope: str
) -> None:
    case = next(case for case in DATASET.cases if case.id == case_id)
    investigation = load_export(case)
    original = load_export(
        next(case for case in DATASET.cases if case.id == "simulated-payment-timeout")
    )
    assert case.query == next(
        case.query for case in DATASET.cases if case.id == "simulated-payment-timeout"
    )
    assert investigation.request == original.request
    assert investigation.report.evidence[0].summary == original.report.evidence[0].summary
    observation = next(item for item in investigation.report.evidence if item.id == observation_id)
    assert reported_fact in observation.summary
    assert evidence_time_scope(investigation.request, observation).value == time_scope
    if observation_id == "log-configuration":
        assert observation.start_time == original.report.evidence[0].start_time
    assert observation_id not in {item.id for item in original.report.evidence}


def test_scrape_case_admits_labeled_partial_collection_passage() -> None:
    case = next(case for case in DATASET.cases if case.id == "scrape-and-late-health")
    label = next(
        label for label in case.expected_context if label.document_id == "partial-collection"
    )
    runbook = next(
        item
        for item in load_corpus(PROJECT_ROOT / "runbooks")
        if item.metadata.id == label.document_id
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
    labeled_ids = set(matching_chunk_ids(label, chunks))
    hits = tuple(SearchHit(chunk=chunk, score=1.0) for chunk in chunks if chunk.id in labeled_ids)

    assert hits, "The labeled partial-collection passage must exist in the prepared runbook"
    investigation = load_export(case)
    assert applicable_hits(investigation, hits) == hits

    report_without_outcomes = investigation.report.model_copy(update={"source_collections": None})
    export_without_outcomes = investigation.model_copy(update={"report": report_without_outcomes})
    assert applicable_hits(export_without_outcomes, hits) == ()

    context = assemble_context(
        SearchRequest(
            text=case.query,
            service=investigation.request.service,
            environment=investigation.request.environment,
        ),
        hits,
        include_drafts=True,
    ).context
    choices = instruction_choices(context, investigation.report.source_collections)
    (partial_check,) = choices
    assert partial_check.text.startswith("For partial coverage,")
    assert partial_check.allow_evidence_ids is False
    assert partial_check.knowledge_id in labeled_ids
    assert instruction_choices(context, None) == ()

    plan = recommendation_schema(
        [item.id for item in investigation.report.evidence], choices
    ).model_validate(
        {
            "checks": [
                {
                    "instruction_index": 0,
                    "reason": "Recorded metric collection is partial.",
                    "evidence_ids": [],
                }
            ],
            "limitations": [],
        }
    )
    (check,) = render_recommendations(plan, choices).checks
    assert check.action == HISTORICAL_CHECK_CONDITION + partial_check.text
    assert check.knowledge_ids == (partial_check.knowledge_id,)
    assert check.evidence_ids == ()
    assert partial_check.collection_reason is not None
    assert check.reason == partial_check.collection_reason

    invalid = plan.model_dump(mode="json")
    invalid["checks"][0]["evidence_ids"] = ["metric-up"]
    with pytest.raises(ValidationError):
        recommendation_schema(
            [item.id for item in investigation.report.evidence], choices
        ).model_validate(invalid)


def test_scrape_case_distinguishes_export_omissions_from_unknown_retention() -> None:
    case = next(case for case in DATASET.cases if case.id == "scrape-and-late-health")
    investigation = load_export(case)
    report = investigation.report
    # These statements define the synthetic case, not automatic semantic grading.
    assert (
        "Historical health observations and distributed traces were not supplied in this export."
        in report.missing_data
    )
    assert (
        "Availability of retained historical health observations and distributed traces "
        "in other systems was not checked."
    ) in report.missing_data
    assert "Historical health observations and distributed traces are unavailable." not in (
        report.missing_data
    )
    assert {item.id for item in report.evidence} == {"log-1", "metric-up", "actuator-health"}
    snapshot = next(item for item in report.evidence if item.source == EvidenceSource.ACTUATOR)
    assert evidence_time_scope(investigation.request, snapshot).value == "after_window"
    outcomes = {item.source: item for item in report.source_collections or ()}
    assert outcomes[EvidenceSource.METRIC].status == CollectionStatus.PARTIAL
    assert outcomes[EvidenceSource.METRIC].evidence_count == 1
    assert outcomes[EvidenceSource.ACTUATOR].status == CollectionStatus.COLLECTED
