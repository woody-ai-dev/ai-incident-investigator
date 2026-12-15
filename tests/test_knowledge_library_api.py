import json
import os
import sys
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from threading import Barrier
from typing import NoReturn

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ai_incident_investigator.knowledge import router as knowledge_router
from ai_incident_investigator.knowledge.corpus import load_knowledge_corpus
from ai_incident_investigator.knowledge.documents import (
    MAX_SOURCE_BYTES,
    KnowledgeDocument,
    KnowledgeMetadata,
)
from ai_incident_investigator.knowledge.extraction import LocalDocumentExtractor


@pytest.fixture
def library_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "knowledge"
    directory.mkdir()
    (directory / "catalog.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "include_runbooks": False,
                "documents": [
                    {
                        "id": "deployment-notes",
                        "title": "Deployment notes",
                        "file": "knowledge/deployment-notes.md",
                        "document_type": "deployment",
                        "service": "order-service",
                        "environment": "local",
                        "owner": "ops",
                        "status": "draft",
                        "version": 2,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("KNOWLEDGE_ROOT", str(tmp_path))
    return tmp_path


def test_knowledge_list_reads_metadata_and_keeps_paths_private(
    app: FastAPI, library_root: Path
) -> None:
    response = TestClient(app).get("/knowledge/library")
    assert response.status_code == 200
    assert response.json() == {
        "folders": [],
        "documents": [
            {
                "id": "deployment-notes",
                "title": "Deployment notes",
                "format": "md",
                "service": "order-service",
                "environment": "local",
                "status": "draft",
                "version": 2,
                "folder_id": None,
                "can_upload_version": True,
            }
        ],
    }


def test_disabled_knowledge_library_returns_service_unavailable(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KNOWLEDGE_ROOT", raising=False)
    assert TestClient(app).get("/knowledge/library").status_code == 503


def test_index_status_with_only_drafts_skips_extraction_and_qdrant(
    app: FastAPI, library_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden() -> NoReturn:
        raise AssertionError("An empty approved index must not connect to Qdrant")

    monkeypatch.setattr(knowledge_router, "connect_for_library_index_status", forbidden)
    response = TestClient(app).get("/knowledge/index-status")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json() == {
        "schema_version": 1,
        "mode": "approved",
        "status": "empty",
        "collection": None,
        "chunk_count": 0,
        "indexed_point_count": None,
        "documents": [],
    }


@pytest.mark.skipif(sys.platform == "win32", reason="Draft approval uses POSIX filesystem locking")
def test_index_status_tracks_the_current_approved_collection(
    app: FastAPI, library_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qdrant_client = pytest.importorskip("qdrant_client")
    from qdrant_client.http.exceptions import ResponseHandlingException

    from ai_incident_investigator.knowledge.embeddings import OpenAIEmbedder
    from ai_incident_investigator.knowledge.retrieval_chunks import prepare_corpus_chunks
    from ai_incident_investigator.knowledge.vector_index import QdrantKnowledgeIndex

    class FixtureEmbedder:
        spec = OpenAIEmbedder.spec

        def embed(self, texts: Sequence[str]) -> list[list[float]]:
            return [[1.0, *([0.0] * (self.spec.dimensions - 1))] for _ in texts]

    def forbidden(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("The index status check must not embed documents")

    def unavailable(**kwargs: object) -> NoReturn:
        raise ResponseHandlingException(OSError("fixture-only diagnostic"))

    directory = library_root / "knowledge"
    catalog = directory / "catalog.json"
    contents = json.loads(catalog.read_bytes())
    contents["documents"].append(
        {
            **contents["documents"][0],
            "id": "approved-notes",
            "file": "knowledge/approved-notes.md",
            "status": "approved",
            "reviewed_by": "Reviewer",
        }
    )
    catalog.write_text(json.dumps(contents), encoding="utf-8")
    (directory / "approved-notes.md").write_text("# Approved notes", encoding="utf-8")
    client = TestClient(app)
    url = "/knowledge/index-status"

    connection = qdrant_client.QdrantClient(":memory:")
    try:
        index = QdrantKnowledgeIndex(connection, FixtureEmbedder())
        chunks = prepare_corpus_chunks(load_knowledge_corpus(library_root))
        preview = index.build(chunks, include_drafts=True)
        with monkeypatch.context() as patch:
            patch.setattr(OpenAIEmbedder, "__init__", forbidden)
            patch.setattr(connection, "close", lambda: None)
            patch.setattr(qdrant_client, "QdrantClient", lambda **kwargs: connection)

            missing = client.get(url).json()
            assert missing["status"] == "missing"
            assert missing["collection"] == index.collection_name(chunks)
            assert not connection.collection_exists(missing["collection"])
            assert missing["collection"] != preview
            assert [document["id"] for document in missing["documents"]] == ["approved-notes"]

            collection = index.build(chunks)
            ready = client.get(url).json()
            assert ready["status"] == "ready"
            assert ready["indexed_point_count"] == ready["chunk_count"] == len(chunks)

            (directory / "deployment-notes.md").write_text("# Deployment notes", encoding="utf-8")
            assert client.get(url).json() == ready
            draft_url = "/knowledge/documents/deployment-notes"
            review = client.get(f"{draft_url}/preview").json()["review"]
            approval = client.post(
                f"{draft_url}/approval",
                json={"review_fingerprint": review["fingerprint"], "reviewed_by": "Reviewer"},
                headers=UPLOAD_HEADERS,
            )
            assert approval.status_code == 200
            changed = client.get(url).json()
            assert changed["status"] == "missing"
            assert changed["collection"] != collection
            assert [document["id"] for document in changed["documents"]] == [
                "approved-notes",
                "deployment-notes",
            ]
            assert connection.collection_exists(collection)

            patch.setattr(qdrant_client, "QdrantClient", unavailable)
            response = client.get(url)
            assert response.status_code == 503
            assert response.json()["detail"] == (
                "Could not check the index. Check the Qdrant service and credentials."
            )
    finally:
        connection.close()


@pytest.mark.skipif(sys.platform == "win32", reason="Folder writes use POSIX filesystem locking")
def test_creates_and_updates_folders_without_changing_corpus(
    app: FastAPI, library_root: Path
) -> None:
    client = TestClient(app)
    catalog = library_root / "knowledge/catalog.json"
    original = catalog.read_bytes()
    response = client.post("/knowledge/folders", json={"name": " Operations "})
    assert response.status_code == 201
    folder = response.json()
    assert folder["name"] == "Operations"
    assert client.post("/knowledge/folders", json={"name": "operations"}).status_code == 409
    assert client.post("/knowledge/folders", json={"name": "   "}).status_code == 422

    url = "/knowledge/documents/deployment-notes/folder"
    assert (
        client.put(url, json={"folder_id": "00000000-0000-4000-8000-000000000001"}).status_code
        == 404
    )
    assert (
        client.put("/knowledge/documents/unknown/folder", json={"folder_id": None}).status_code
        == 404
    )
    moved = client.put(url, json={"folder_id": folder["id"]})
    assert moved.status_code == 200
    assert moved.json()["folder_id"] == folder["id"]
    assert moved.json()["version"] == 2
    library = TestClient(app).get("/knowledge/library").json()
    assert library["folders"] == [folder]
    assert library["documents"] == [moved.json()]
    assert client.put(url, json={"folder_id": None}).json()["folder_id"] is None
    assert catalog.read_bytes() == original


@pytest.mark.skipif(sys.platform == "win32", reason="Folder writes use POSIX filesystem locking")
def test_delete_folder_unfiles_only_its_documents(app: FastAPI, library_root: Path) -> None:
    client = TestClient(app)
    catalog = library_root / "knowledge/catalog.json"
    data = json.loads(catalog.read_bytes())
    data["documents"].append(
        {
            **data["documents"][0],
            "id": "other-notes",
            "file": "knowledge/other-notes.md",
            "title": "Other notes",
        }
    )
    catalog.write_text(json.dumps(data), encoding="utf-8")
    original = catalog.read_bytes()
    source = catalog.parent / "deployment-notes.md"
    source.write_bytes(b"# Deployment notes\n")
    target = client.post("/knowledge/folders", json={"name": "Operations"}).json()
    other = client.post("/knowledge/folders", json={"name": "Other"}).json()
    for document_id, folder in (("deployment-notes", target), ("other-notes", other)):
        response = client.put(
            f"/knowledge/documents/{document_id}/folder", json={"folder_id": folder["id"]}
        )
        assert response.status_code == 200

    url = f"/knowledge/folders/{target['id']}"
    assert client.delete("/knowledge/folders/invalid-id").status_code == 422
    response = client.delete(url)
    assert response.status_code == 204
    assert response.content == b""
    library = TestClient(app).get("/knowledge/library").json()
    assert library["folders"] == [other]
    assert {document["id"]: document["folder_id"] for document in library["documents"]} == {
        "deployment-notes": None,
        "other-notes": other["id"],
    }
    assert library["documents"][0]["status"] == "draft"
    assert library["documents"][0]["version"] == 2
    assert catalog.read_bytes() == original
    assert source.read_bytes() == b"# Deployment notes\n"
    assert client.delete(url).status_code == 204
    assert client.get("/knowledge/library").json() == library


@pytest.mark.skipif(sys.platform == "win32", reason="Folder writes use POSIX filesystem locking")
def test_delete_folder_keeps_existing_state_if_atomic_update_fails(
    app: FastAPI, library_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TestClient(app)
    folder = client.post("/knowledge/folders", json={"name": "Operations"}).json()
    response = client.put(
        "/knowledge/documents/deployment-notes/folder", json={"folder_id": folder["id"]}
    )
    assert response.status_code == 200
    sidecar = library_root / "knowledge/folders.json"
    before = sidecar.read_bytes()

    def failed_replace(source: Path, destination: Path) -> None:
        raise OSError("simulated write failure")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", failed_replace)
        assert client.delete(f"/knowledge/folders/{folder['id']}").status_code == 503

    assert sidecar.read_bytes() == before
    assert client.get("/knowledge/library").json()["folders"] == [folder]


UPLOAD_FIELDS = {
    "id": "incident-review",
    "title": "Incident review",
    "document_type": "postmortem",
    "service": "order-service",
    "environment": "local",
    "owner": "ops",
}
UPLOAD_HEADERS = {"X-Requested-With": "XMLHttpRequest"}


def _draft_parts(filename: str, content: bytes) -> dict[str, tuple[str | None, bytes]]:
    return {
        "file": (filename, content),
        "metadata": (None, json.dumps(UPLOAD_FIELDS).encode()),
    }


def _version_parts(
    content: bytes, *, version: int = 2, status: str = "draft"
) -> dict[str, tuple[str | None, bytes]]:
    return {
        "file": ("deployment.md", content),
        "metadata": (
            None,
            json.dumps({"expected_version": version, "expected_status": status}).encode(),
        ),
    }


@pytest.mark.skipif(sys.platform == "win32", reason="Draft writes use POSIX filesystem locking")
def test_upload_new_version_preserves_the_document_and_requires_review_again(
    app: FastAPI, library_root: Path
) -> None:
    client = TestClient(app)
    directory = library_root / "knowledge"
    source = directory / "deployment-notes.md"
    original = b"# Deployment notes\n\nReview the deployment log.\n"
    replacement = b"# Deployment notes\r\n\r\nReview the new deployment log.\r\n"
    source.write_bytes(original)
    path = directory / "catalog.json"
    contents = json.loads(path.read_bytes())
    contents["documents"][0]["applicability"] = [{"kind": "log_prefix", "prefix": "Job failed"}]
    path.write_text(json.dumps(contents), encoding="utf-8")

    url = "/knowledge/documents/deployment-notes"
    folder = client.post("/knowledge/folders", json={"name": "Operations"}).json()
    assert client.put(f"{url}/folder", json={"folder_id": folder["id"]}).is_success
    first = client.get(f"{url}/preview").json()
    fingerprint = first["review"]["fingerprint"]
    assert client.post(
        f"{url}/approval",
        headers=UPLOAD_HEADERS,
        json={"review_fingerprint": fingerprint, "reviewed_by": "Reviewer"},
    ).is_success
    approved = json.loads(path.read_bytes())["documents"][0]
    assert [doc.metadata.version for doc in load_knowledge_corpus(library_root)] == [2]

    assert client.post(f"{url}/versions", files=_version_parts(replacement)).status_code == 403
    assert (
        client.post(
            f"{url}/versions", headers=UPLOAD_HEADERS, files=_version_parts(replacement)
        ).status_code
        == 409
    )
    parts = _version_parts(replacement, status="approved")
    uploaded = client.post(f"{url}/versions", headers=UPLOAD_HEADERS, files=parts)
    assert uploaded.status_code == 201
    assert uploaded.json() == {
        "id": "deployment-notes",
        "version": 3,
        "status": "draft",
        "format": "md",
    }
    catalogued = json.loads(path.read_bytes())["documents"]
    assert len(catalogued) == 1
    entry = catalogued[0]
    expected = {**approved, "version": 3, "status": "draft", "reviewed_by": None}
    del expected["source_review"]
    assert entry == {**expected, "file": entry["file"]}
    assert entry["file"] != approved["file"]
    assert source.read_bytes() == original
    assert (library_root / entry["file"]).read_bytes() == replacement
    assert load_knowledge_corpus(library_root) == ()
    assert client.post(f"{url}/versions", headers=UPLOAD_HEADERS, files=parts).status_code == 409
    listed = client.get("/knowledge/library").json()["documents"]
    assert [(doc["id"], doc["version"], doc["folder_id"]) for doc in listed] == [
        ("deployment-notes", 3, folder["id"])
    ]

    assert (
        client.post(
            f"{url}/approval",
            headers=UPLOAD_HEADERS,
            json={"review_fingerprint": fingerprint, "reviewed_by": "Reviewer"},
        ).status_code
        == 409
    )
    latest = client.get(f"{url}/preview").json()
    assert latest["review"]["fingerprint"] != fingerprint
    assert latest["source_sha256"] == sha256(replacement).hexdigest()
    assert "new deployment log" in latest["chunks"][0]["content"]
    assert client.post(
        f"{url}/approval",
        headers=UPLOAD_HEADERS,
        json={"review_fingerprint": latest["review"]["fingerprint"], "reviewed_by": "Reviewer"},
    ).is_success
    assert [doc.metadata.version for doc in load_knowledge_corpus(library_root)] == [3]


@pytest.mark.skipif(sys.platform == "win32", reason="Draft writes use POSIX filesystem locking")
def test_failed_version_upload_leaves_the_current_document_intact(
    app: FastAPI, library_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TestClient(app)
    directory = library_root / "knowledge"
    source = directory / "deployment-notes.md"
    source.write_text("# Original", encoding="utf-8")
    path = directory / "catalog.json"
    original = path.read_bytes()
    url = "/knowledge/documents/deployment-notes/versions"

    invalid = client.post(url, headers=UPLOAD_HEADERS, files=_version_parts(b"\xff"))
    assert invalid.status_code == 422

    def failed_replace(source: Path, destination: Path) -> None:
        raise OSError("simulated catalog write failure")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", failed_replace)
        failed = client.post(url, headers=UPLOAD_HEADERS, files=_version_parts(b"# Revision"))
    assert failed.status_code == 503
    assert path.read_bytes() == original
    assert sorted(file.name for file in directory.iterdir()) == ["catalog.json", source.name]
    assert source.read_text(encoding="utf-8") == "# Original"


@pytest.mark.skipif(sys.platform == "win32", reason="Draft writes use POSIX filesystem locking")
def test_concurrent_uploads_only_publish_one_next_version(
    app: FastAPI, library_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = library_root / "knowledge"
    original = directory / "deployment-notes.md"
    original.write_bytes(b"# Original")
    url = "/knowledge/documents/deployment-notes/versions"
    extracted = Barrier(2)
    extract = LocalDocumentExtractor.extract

    def extract_together(
        extractor: LocalDocumentExtractor, metadata: KnowledgeMetadata, source: bytes
    ) -> KnowledgeDocument:
        document = extract(extractor, metadata, source)
        extracted.wait(timeout=5)
        return document

    monkeypatch.setattr(LocalDocumentExtractor, "extract", extract_together)

    def upload(content: bytes) -> int:
        with TestClient(app) as client:
            return client.post(
                url, headers=UPLOAD_HEADERS, files=_version_parts(content)
            ).status_code

    sources = [b"# First update", b"# Second update"]
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(upload, sources))

    assert sorted(results) == [201, 409]
    catalog = json.loads((directory / "catalog.json").read_bytes())
    document = catalog["documents"][0]
    assert document["version"] == 3
    assert (library_root / document["file"]).read_bytes() == sources[results.index(201)]
    assert len(list(directory.glob("deployment-notes-revision-*.md"))) == 1
    assert original.read_bytes() == b"# Original"


@pytest.mark.skipif(sys.platform == "win32", reason="Draft writes use POSIX filesystem locking")
def test_upload_preserves_original_bytes_and_supports_folder_placement(
    app: FastAPI, library_root: Path
) -> None:
    client = TestClient(app)
    source = b"# Incident review\r\n\r\nInspect the queue.\r\n"
    parts = _draft_parts("../../Uploaded.MD", source)
    response = client.post("/knowledge/drafts", files=parts, headers=UPLOAD_HEADERS)
    assert response.status_code == 201
    document = response.json()
    assert document["id"] == "incident-review"
    assert document["folder_id"] is None
    assert document["status"] == "draft"
    assert (library_root / "knowledge/incident-review.md").read_bytes() == source
    catalog = json.loads((library_root / "knowledge/catalog.json").read_bytes())
    assert catalog["documents"][-1]["file"] == "knowledge/incident-review.md"
    assert catalog["documents"][-1]["applicability"] == []

    folder = client.post("/knowledge/folders", json={"name": "Operations"}).json()
    moved = client.put(
        "/knowledge/documents/incident-review/folder", json={"folder_id": folder["id"]}
    )
    assert moved.status_code == 200
    assert moved.json()["folder_id"] == folder["id"]
    assert client.post("/knowledge/drafts", files=parts, headers=UPLOAD_HEADERS).status_code == 409
    assert (library_root / "knowledge/incident-review.md").read_bytes() == source


@pytest.mark.parametrize(
    ("filename", "content", "with_header", "status"),
    [
        ("uploaded.md", b"# Valid text\n", False, 403),
        ("uploaded.exe", b"unsupported", True, 415),
        ("uploaded.md", b"", True, 422),
        ("uploaded.md", b"\xff", True, 422),
        ("uploaded.md", b"x" * (MAX_SOURCE_BYTES + 32 * 1024), True, 413),
    ],
)
def test_rejected_upload_keeps_the_catalog_and_sources_unchanged(
    app: FastAPI, library_root: Path, filename: str, content: bytes, with_header: bool, status: int
) -> None:
    catalog = library_root / "knowledge/catalog.json"
    original = catalog.read_bytes()
    response = TestClient(app).post(
        "/knowledge/drafts",
        files=_draft_parts(filename, content),
        headers=UPLOAD_HEADERS if with_header else {},
    )
    assert response.status_code == status
    assert catalog.read_bytes() == original
    assert list(catalog.parent.iterdir()) == [catalog]


def test_upload_rejects_file_over_limit_within_the_multipart_envelope(
    app: FastAPI, library_root: Path
) -> None:
    response = TestClient(app).post(
        "/knowledge/drafts",
        files=_draft_parts("uploaded.md", b"x" * (MAX_SOURCE_BYTES + 1)),
        headers=UPLOAD_HEADERS,
    )
    assert response.status_code == 413
    assert response.json()["detail"] == "The file exceeds the 10 MiB limit."


@pytest.mark.document_conversion
@pytest.mark.skipif(sys.platform == "win32", reason="Draft writes use POSIX filesystem locking")
@pytest.mark.parametrize("filename", ["service-overview.html", "text-native.pdf"])
def test_upload_accepts_existing_html_and_pdf_fixtures(
    app: FastAPI, library_root: Path, filename: str
) -> None:
    pytest.importorskip("docling")
    fixture = Path(__file__).parent / "fixtures" / "knowledge" / filename
    content = fixture.read_bytes()
    response = TestClient(app).post(
        "/knowledge/drafts", files=_draft_parts(filename, content), headers=UPLOAD_HEADERS
    )
    assert response.status_code == 201
    assert (library_root / f"knowledge/incident-review{fixture.suffix}").read_bytes() == content
    preview = TestClient(app).get("/knowledge/documents/incident-review/preview")
    assert preview.status_code == 200
    payload = preview.json()
    assert payload["source_sha256"] == sha256(content).hexdigest()
    location = payload["chunks"][0]["location"]
    assert location["kind"] == "docling"
    assert bool(location["pages"]) == (fixture.suffix == ".pdf")


def test_preview_paginates_only_the_selected_source(app: FastAPI, library_root: Path) -> None:
    directory = library_root / "knowledge"
    catalog = directory / "catalog.json"
    data = json.loads(catalog.read_bytes())
    data["documents"].append(
        {**data["documents"][0], "id": "missing-source", "file": "knowledge/missing.md"}
    )
    catalog.write_text(json.dumps(data), encoding="utf-8")
    before = catalog.read_bytes()
    content = "".join(f"## Section {number}\n\nReview logs.\n\n" for number in range(1, 15))
    (directory / "deployment-notes.md").write_text(content, encoding="utf-8")
    client = TestClient(app)
    url = "/knowledge/documents/deployment-notes/preview"
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    first = response.json()
    assert first["source_sha256"] == sha256(content.encode()).hexdigest()
    assert first["version"] == 2
    assert first["status"] == "draft"
    assert first["page"] == 1
    assert first["page_count"] == 2
    assert first["chunk_count"] == 14
    assert len(first["chunks"]) == 12
    assert first["chunks"][0]["location"]["start_line"] == 1
    assert "Review logs." in first["chunks"][0]["content"]

    last = client.get(url, params={"page": 2}).json()
    assert [chunk["ordinal"] for chunk in last["chunks"]] == [12, 13]
    assert last["chunks"][-1]["section"] == "Section 14"
    assert client.get(url, params={"page": 99}).json() == last
    assert client.get(url, params={"page": 0}).status_code == 422
    assert client.get("/knowledge/documents/unknown/preview").status_code == 404
    assert client.get("/knowledge/documents/missing-source/preview").status_code == 503
    assert catalog.read_bytes() == before


@pytest.mark.skipif(sys.platform == "win32", reason="Draft approval uses POSIX filesystem locking")
def test_approves_the_previewed_draft_and_preserves_its_folder(
    app: FastAPI, library_root: Path
) -> None:
    client = TestClient(app)
    directory = library_root / "knowledge"
    catalog = directory / "catalog.json"
    original = json.loads(catalog.read_bytes())
    original["documents"][0]["applicability"] = []
    catalog.write_text(json.dumps(original), encoding="utf-8")
    source = directory / "deployment-notes.md"
    source_bytes = b"# Deployment notes\n\nInspect the deployment record.\n"
    source.write_bytes(source_bytes)
    document_url = "/knowledge/documents/deployment-notes"
    folder = client.post("/knowledge/folders", json={"name": "Operations"}).json()
    assert client.put(f"{document_url}/folder", json={"folder_id": folder["id"]}).is_success
    assignments = (directory / "folders.json").read_bytes()

    preview = client.get(f"{document_url}/preview").json()
    review = preview["review"]
    assert preview["reviewed_by"] is None
    assert review["applicability"] == []
    assert review["owner"] == "ops"
    assert review["service"] == "order-service"
    assert review["environment"] == "local"

    url = f"{document_url}/approval"
    fields = {"review_fingerprint": review["fingerprint"], "reviewed_by": " Alex "}
    assert client.post(url, json=fields).status_code == 403
    assert (
        client.post(url, json={**fields, "reviewed_by": " "}, headers=UPLOAD_HEADERS).status_code
        == 422
    )
    assert client.post(url, json=fields, headers=UPLOAD_HEADERS).json() == {
        "id": "deployment-notes",
        "title": "Deployment notes",
        "status": "approved",
        "reviewed_by": "Alex",
    }
    document = json.loads(catalog.read_bytes())["documents"][0]
    assert document == {
        **original["documents"][0],
        "status": "approved",
        "reviewed_by": "Alex",
        "source_review": {
            "source_sha256": sha256(source_bytes).hexdigest(),
            "fingerprint": document["source_review"]["fingerprint"],
        },
    }
    assert (directory / "folders.json").read_bytes() == assignments
    assert source.read_bytes() == source_bytes
    approved = client.get(f"{document_url}/preview").json()
    assert approved["review"] is None
    assert approved["status"] == "approved"
    assert approved["reviewed_by"] == "Alex"
    assert client.post(url, json=fields, headers=UPLOAD_HEADERS).status_code == 409
    listing = client.get("/knowledge/library").json()["documents"]
    assert [(item["status"], item["folder_id"]) for item in listing] == [("approved", folder["id"])]


@pytest.mark.skipif(sys.platform == "win32", reason="Draft approval uses POSIX filesystem locking")
@pytest.mark.parametrize("changed", ["source", "metadata"])
def test_changed_draft_requires_a_new_preview(
    app: FastAPI, library_root: Path, changed: str
) -> None:
    client = TestClient(app)
    directory = library_root / "knowledge"
    catalog = directory / "catalog.json"
    source = directory / "deployment-notes.md"
    source.write_text("# Deployment notes", encoding="utf-8")
    url = "/knowledge/documents/deployment-notes"
    prior = client.get(f"{url}/preview").json()["review"]["fingerprint"]

    if changed == "source":
        source.write_text("# Updated deployment notes", encoding="utf-8")
    else:
        contents = json.loads(catalog.read_bytes())
        contents["documents"][0]["owner"] = "maintainer"
        catalog.write_text(json.dumps(contents), encoding="utf-8")

    original = catalog.read_bytes()
    response = client.get(f"{url}/preview", params={"page": 2, "review_fingerprint": prior})
    assert response.status_code == 409
    response = client.post(
        f"{url}/approval",
        json={"review_fingerprint": prior, "reviewed_by": "Alex"},
        headers=UPLOAD_HEADERS,
    )
    assert response.status_code == 409
    assert catalog.read_bytes() == original
    current = client.get(f"{url}/preview").json()["review"]["fingerprint"]
    assert current != prior
    assert client.get(
        f"{url}/preview", params={"page": 2, "review_fingerprint": current}
    ).is_success


def test_imported_draft_has_a_preview_without_catalog_approval(
    app: FastAPI, library_root: Path
) -> None:
    catalog = library_root / "knowledge/catalog.json"
    entries = json.loads(catalog.read_bytes())
    entries["include_runbooks"] = True
    catalog.write_text(json.dumps(entries), encoding="utf-8")
    runbooks = library_root / "runbooks"
    runbooks.mkdir()
    entry = {
        **entries["documents"][0],
        "id": "imported-draft",
        "file": "imported-draft.md",
    }
    del entry["document_type"]
    (runbooks / "catalog.json").write_text(
        json.dumps({"schema_version": 1, "documents": [entry]}), encoding="utf-8"
    )
    (runbooks / "imported-draft.md").write_text("# Imported draft", encoding="utf-8")
    client = TestClient(app)
    response = client.get("/knowledge/documents/imported-draft/preview")
    assert response.status_code == 200
    assert response.json()["review"] is None
    listing = client.get("/knowledge/library").json()["documents"]
    assert [(document["id"], document["can_upload_version"]) for document in listing] == [
        ("deployment-notes", True),
        ("imported-draft", False),
    ]
    response = client.post(
        "/knowledge/documents/imported-draft/approval",
        json={"review_fingerprint": "a" * 64, "reviewed_by": "Alex"},
        headers=UPLOAD_HEADERS,
    )
    assert response.status_code == 404
    response = client.post(
        "/knowledge/documents/imported-draft/versions",
        headers=UPLOAD_HEADERS,
        files=_version_parts(b"# Revision"),
    )
    assert response.status_code == 404
