import json
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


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
