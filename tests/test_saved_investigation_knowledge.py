import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ai_incident_investigator.dependencies import get_investigation_store
from ai_incident_investigator.investigations.records import StoredInvestigation
from ai_incident_investigator.knowledge.recommendations import InvestigationExport

EXPORT = (
    Path(__file__).resolve().parents[1]
    / "evals/fixtures/knowledge-recommendations/simulated-payment-timeout.json"
)


@pytest.fixture
def saved_investigation(app: FastAPI) -> StoredInvestigation:
    export = InvestigationExport.model_validate_json(EXPORT.read_bytes())
    record = StoredInvestigation(duration_ms=50, request=export.request, report=export.report)

    class ReadOnlyStore:
        def get(self, investigation_id: UUID) -> StoredInvestigation | None:
            return record if investigation_id == record.id else None

    app.dependency_overrides[get_investigation_store] = ReadOnlyStore
    return record


@pytest.fixture
def catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("KNOWLEDGE_ROOT", str(tmp_path))
    path = tmp_path / "knowledge/catalog.json"
    path.parent.mkdir()
    return path


def write_catalog(path: Path, *documents: dict[str, object]) -> None:
    path.write_text(
        json.dumps({"schema_version": 2, "include_runbooks": False, "documents": documents}),
        encoding="utf-8",
    )


def test_saved_report_lists_only_applicable_approved_documents(
    app: FastAPI, saved_investigation: StoredInvestigation, catalog: Path
) -> None:
    base = {
        "title": "Payment timeout guide",
        "document_type": "runbook",
        "service": "order-service",
        "environment": "local",
        "owner": "fixture-owner",
        "version": 3,
        "status": "approved",
        "reviewed_by": "Reviewer",
        "applicability": [{"kind": "log_prefix", "prefix": "Payment request timed out"}],
    }
    write_catalog(
        catalog,
        {**base, "id": "payment-guide", "file": "knowledge/payment.md"},
        {**base, "id": "reference", "file": "knowledge/reference.md", "applicability": []},
        {
            **base,
            "id": "heap-guide",
            "file": "knowledge/heap.md",
            "applicability": [{"kind": "metric", "evidence_id": "metric-jvm-heap"}],
        },
        {
            **base,
            "id": "draft-guide",
            "file": "knowledge/draft.md",
            "status": "draft",
            "reviewed_by": None,
        },
        {**base, "id": "other-env", "file": "knowledge/prod.md", "environment": "production"},
        {**base, "id": "other-service", "file": "knowledge/other.md", "service": "other"},
    )

    client = TestClient(app)
    report_url = f"/investigations/{saved_investigation.id}"
    original_report = client.get(report_url).json()
    response = client.get(f"{report_url}/knowledge-documents")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json() == [
        {"id": "payment-guide", "title": "Payment timeout guide", "version": 3}
    ]
    assert client.get(report_url).json() == original_report
    assert client.get(f"/investigations/{uuid4()}/knowledge-documents").status_code == 404

    write_catalog(catalog)
    assert client.get(f"{report_url}/knowledge-documents").json() == []


def test_catalog_failure_does_not_prevent_opening_the_saved_report(
    app: FastAPI,
    saved_investigation: StoredInvestigation,
    catalog: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = TestClient(app)
    report_url = f"/investigations/{saved_investigation.id}"
    catalog.write_text("invalid catalog", encoding="utf-8")
    response = client.get(f"{report_url}/knowledge-documents")
    assert response.status_code == 503
    assert response.json() == {"detail": "Knowledge catalog is unavailable."}
    assert client.get(report_url).status_code == 200

    monkeypatch.delenv("KNOWLEDGE_ROOT")
    response = client.get(f"{report_url}/knowledge-documents")
    assert response.status_code == 503
    assert response.json() == {"detail": "Knowledge library is not configured."}
