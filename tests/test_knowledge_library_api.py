import json
import os
import sys
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ai_incident_investigator.knowledge.documents import MAX_SOURCE_BYTES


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
            }
        ],
    }


def test_disabled_knowledge_library_returns_service_unavailable(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KNOWLEDGE_ROOT", raising=False)
    assert TestClient(app).get("/knowledge/library").status_code == 503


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
