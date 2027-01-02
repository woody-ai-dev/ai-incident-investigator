import json
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ai_incident_investigator.dependencies import get_investigation_store
from ai_incident_investigator.investigations.ports import (
    KnowledgeChecksConflict,
    KnowledgeGenerationInProgress,
    StoredKnowledgeChecks,
)
from ai_incident_investigator.investigations.records import StoredInvestigation
from ai_incident_investigator.knowledge import passage_search, saved_checks
from ai_incident_investigator.knowledge.corpus import load_knowledge_corpus
from ai_incident_investigator.knowledge.embeddings import EmbeddingSpec
from ai_incident_investigator.knowledge.recommendations import (
    InvestigationExport,
    KnowledgeCheck,
    KnowledgeRecommendations,
    SavedKnowledgeChecks,
)
from ai_incident_investigator.knowledge.retrieval_chunks import prepare_corpus_chunks
from ai_incident_investigator.knowledge.retrieval_context import KnowledgeContext
from ai_incident_investigator.knowledge.vector_index import QdrantKnowledgeIndex
from ai_incident_investigator.llm.knowledge_recommender import RecommendationResult, build_input
from ai_incident_investigator.usage.models import LLMUsage, TokenUsage

EXPORT = (
    Path(__file__).resolve().parents[1]
    / "evals/fixtures/knowledge-recommendations/simulated-payment-timeout.json"
)
SEARCH_HEADERS = {"X-Requested-With": "XMLHttpRequest"}


@pytest.fixture
def saved_investigation(app: FastAPI) -> StoredInvestigation:
    export = InvestigationExport.model_validate_json(EXPORT.read_bytes())
    record = StoredInvestigation(duration_ms=50, request=export.request, report=export.report)

    class FixtureStore:
        checks: SavedKnowledgeChecks | None = None
        revision = 0
        generation_id: UUID | None = None
        generation_failed = False

        def get(self, investigation_id: UUID) -> StoredInvestigation | None:
            return record if investigation_id == record.id else None

        def get_knowledge_checks(self, investigation_id: UUID) -> StoredKnowledgeChecks:
            assert investigation_id == record.id
            return StoredKnowledgeChecks(
                snapshot=self.checks,
                revision=self.revision,
                generation_status=(
                    "running"
                    if self.generation_id is not None
                    else "failed"
                    if self.generation_failed
                    else "idle"
                ),
            )

        @contextmanager
        def reserve_knowledge_generation(
            self, investigation_id: UUID, expected_revision: int
        ) -> Iterator[UUID]:
            assert investigation_id == record.id
            if expected_revision != self.revision:
                raise KnowledgeChecksConflict
            if self.generation_id is not None:
                raise KnowledgeGenerationInProgress
            self.generation_id = uuid4()
            self.generation_failed = False
            try:
                yield self.generation_id
            except Exception:
                self.generation_failed = True
                raise
            finally:
                self.generation_id = None

        def save_knowledge_checks(
            self,
            investigation_id: UUID,
            checks: SavedKnowledgeChecks,
            *,
            expected_revision: int | None = None,
            generation_id: UUID | None = None,
        ) -> None:
            assert investigation_id == record.id
            if expected_revision is not None and expected_revision != self.revision:
                raise KnowledgeChecksConflict
            assert generation_id is not None and generation_id == self.generation_id
            self.checks = checks
            self.revision += 1

    store = FixtureStore()
    app.dependency_overrides[get_investigation_store] = lambda: store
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


def test_passage_search_checks_the_current_approved_index_before_embedding(
    app: FastAPI,
    saved_investigation: StoredInvestigation,
    catalog: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    qdrant = pytest.importorskip("qdrant_client")

    class FixtureEmbedder:
        spec = EmbeddingSpec(provider="fixture", model="fixture", dimensions=3)

        def __init__(self) -> None:
            self.calls: list[tuple[str, ...]] = []

        def embed(self, texts: Sequence[str]) -> list[list[float]]:
            self.calls.append(tuple(texts))
            return [[1.0, 0.0, 1.0] for _ in texts]

    approved = {
        "id": "payment-guide",
        "title": "Payment timeout guide",
        "file": "knowledge/payment.md",
        "document_type": "runbook",
        "service": "order-service",
        "environment": "local",
        "owner": "fixture-owner",
        "version": 3,
        "status": "approved",
        "reviewed_by": "Reviewer",
    }
    write_catalog(
        catalog,
        approved,
        {**approved, "id": "reference", "file": "knowledge/reference.md", "applicability": []},
        {
            **approved,
            "id": "draft",
            "file": "knowledge/draft.md",
            "status": "draft",
            "reviewed_by": None,
        },
    )
    (catalog.parent / "payment.md").write_text("# Checks\n\nInspect the retained timeout logs.\n")
    (catalog.parent / "reference.md").write_text("# Reference\n\nReference only.\n")
    url = f"/investigations/{saved_investigation.id}/knowledge-passages/search"
    client = TestClient(app)

    assert client.post(url, json={"query": "timeout"}).status_code == 403
    assert client.post(url, json={"query": " "}, headers=SEARCH_HEADERS).status_code == 422
    assert client.post(url, json={"query": "timeout"}, headers=SEARCH_HEADERS).status_code == 503

    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-only")
    embedder = FixtureEmbedder()
    monkeypatch.setattr(passage_search, "OpenAI", lambda **kwargs: nullcontext())
    monkeypatch.setattr(passage_search, "OpenAIEmbedder", lambda client: embedder)
    with closing(qdrant.QdrantClient(":memory:")) as connection:
        monkeypatch.setattr(
            passage_search, "connect_to_knowledge_index", lambda: nullcontext(connection)
        )
        missing = client.post(url, json={"query": "timeout"}, headers=SEARCH_HEADERS)
        assert missing.status_code == 409
        assert embedder.calls == []

        index = QdrantKnowledgeIndex(connection, FixtureEmbedder())
        chunks = prepare_corpus_chunks(load_knowledge_corpus(catalog.parent.parent))
        index.build(chunks)

        result = client.post(url, json={"query": " timeout "}, headers=SEARCH_HEADERS)
        assert result.status_code == 200
        assert result.headers["Cache-Control"] == "no-store"
        (passage,) = result.json()
        assert passage["document_id"] == "payment-guide"
        assert passage["version"] == 3
        assert "Inspect the retained timeout logs." in passage["content"]
        source = next(chunk.source for chunk in chunks if chunk.id == passage["id"])
        assert passage["location"] == source.location.model_dump(mode="json")
        assert embedder.calls == [("timeout",)]


def test_passage_search_skips_external_clients_without_applicable_documents(
    app: FastAPI,
    saved_investigation: StoredInvestigation,
    catalog: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_catalog(catalog)

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("An empty applicable scope needs no clients")

    monkeypatch.setattr(passage_search, "OpenAI", forbidden)
    monkeypatch.setattr(passage_search, "connect_to_knowledge_index", forbidden)
    response = TestClient(app).post(
        f"/investigations/{saved_investigation.id}/knowledge-passages/search",
        json={"query": "timeout"},
        headers=SEARCH_HEADERS,
    )
    assert response.status_code == 200
    assert response.json() == []


def test_generate_checks_revalidates_passages_before_calling_the_model(
    app: FastAPI,
    saved_investigation: StoredInvestigation,
    catalog: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approved = {
        "id": "payment-guide",
        "title": "Payment timeout guide",
        "file": "knowledge/payment.md",
        "document_type": "runbook",
        "service": "order-service",
        "environment": "local",
        "owner": "fixture-owner",
        "version": 3,
        "status": "approved",
        "reviewed_by": "Reviewer",
    }
    write_catalog(
        catalog,
        approved,
        {**approved, "id": "escalation", "file": "knowledge/escalation.md"},
        {**approved, "id": "reference", "file": "knowledge/reference.md", "applicability": []},
        {**approved, "id": "other", "file": "knowledge/other.md", "environment": "production"},
    )
    for filename in ("payment.md", "escalation.md", "reference.md", "other.md"):
        (catalog.parent / filename).write_text(
            "# Retained logs\n\nInspect the retained timeout logs.\n", encoding="utf-8"
        )
    chunks = {
        chunk.document.id: chunk.id
        for chunk in prepare_corpus_chunks(load_knowledge_corpus(catalog.parent.parent))
    }
    calls: list[str] = []
    evidence_id = saved_investigation.report.evidence[0].id
    recommendation = KnowledgeRecommendations(
        checks=(
            KnowledgeCheck(
                action="Inspect the retained timeout logs.",
                reason="The report records a timeout.",
                evidence_ids=(evidence_id,),
                knowledge_ids=(chunks["payment-guide"],),
            ),
        ),
    )
    usage = LLMUsage(
        requested_model="fixture-model",
        response_model="fixture-response-model",
        started_at=saved_investigation.created_at,
        duration_ms=1500,
        tokens=TokenUsage(
            input_tokens=800, cached_input_tokens=100, output_tokens=200, total_tokens=1000
        ),
    )

    class FixtureRecommender:
        def __init__(self, provider: object, model: str) -> None:
            assert model == "fixture-model"

        def recommend(
            self, investigation: InvestigationExport, context: KnowledgeContext
        ) -> RecommendationResult:
            calls.append(build_input(investigation, context))
            if len(calls) == 1:
                active = TestClient(app).get(url)
                assert active.headers["X-Knowledge-Generation-In-Progress"] == "true"
                assert active.headers["X-Knowledge-Generation-Status"] == "running"
                assert active.headers["ETag"] == initial.headers["ETag"]
                duplicate = TestClient(app).post(url, json=body, headers=initial_headers)
                assert duplicate.status_code == 409
                assert "already being generated" in duplicate.json()["detail"]
            return RecommendationResult(recommendations=recommendation, usage=usage)

    monkeypatch.setattr(saved_checks, "OpenAI", lambda **kwargs: nullcontext())
    monkeypatch.setattr(saved_checks, "OpenAIKnowledgeRecommender", FixtureRecommender)
    client = TestClient(app)
    report_url = f"/investigations/{saved_investigation.id}"
    url = f"{report_url}/knowledge-checks"
    selected = [chunks["escalation"], chunks["payment-guide"]]
    body = {"passage_ids": selected}
    original = client.get(report_url).json()

    initial = client.get(url)
    assert initial.json() is None
    assert initial.headers["ETag"] == '"0"'
    assert initial.headers["X-Knowledge-Generation-In-Progress"] == "false"
    assert initial.headers["X-Knowledge-Generation-Status"] == "idle"
    assert client.post(url, json=body).status_code == 403
    assert client.post(url, json=body, headers=SEARCH_HEADERS).status_code == 503
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-only")
    monkeypatch.setenv("OPENAI_MODEL", "fixture-model")
    for passage in (chunks["reference"], chunks["other"], "chunk-" + "f" * 64):
        response = client.post(url, json={"passage_ids": [passage]}, headers=SEARCH_HEADERS)
        assert response.status_code == 409
    assert calls == []
    assert client.get(url).headers["X-Knowledge-Generation-Status"] == "failed"

    initial_headers = {**SEARCH_HEADERS, "If-Match": initial.headers["ETag"]}
    response = client.post(url, json=body, headers=initial_headers)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json() == recommendation.model_dump(mode="json")
    payload = json.loads(calls[0])
    assert payload["evidence"] == original["report"]["evidence"]
    assert [item["knowledge_id"] for item in payload["knowledge_context"]["chunks"]] == selected
    assert client.get(report_url).json() == original
    assert client.get(url).headers["X-Knowledge-Generation-Status"] == "idle"
    assert client.post(url, json=body, headers=initial_headers).status_code == 412
    assert len(calls) == 1

    (catalog.parent / "payment.md").write_text("# Revised guide", encoding="utf-8")
    assert client.post(url, json=body, headers=SEARCH_HEADERS).status_code == 409
    assert len(calls) == 1
    monkeypatch.delenv("KNOWLEDGE_ROOT")
    monkeypatch.setenv("LLM_ENABLED", "false")
    snapshot = client.get(url)
    assert snapshot.status_code == 200
    assert snapshot.headers["Cache-Control"] == "no-store"
    assert snapshot.headers["ETag"] == '"1"'
    assert snapshot.headers["X-Knowledge-Generation-In-Progress"] == "false"
    assert snapshot.headers["X-Knowledge-Generation-Status"] == "failed"
    assert snapshot.json()["recommendations"] == recommendation.model_dump(mode="json")
    assert snapshot.json()["generation_usage"] == usage.model_dump(mode="json")
    inputs = snapshot.json()["input_passages"]
    assert [item["id"] for item in inputs] == selected
    assert all("content" not in item for item in inputs)
    (passage,) = snapshot.json()["passages"]
    assert inputs[1] == {key: value for key, value in passage.items() if key != "content"}
    assert passage["version"] == 3
    assert "Inspect the retained timeout logs." in passage["content"]
