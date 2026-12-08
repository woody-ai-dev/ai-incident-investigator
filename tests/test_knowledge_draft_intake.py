import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

import pytest

from ai_incident_investigator.knowledge.corpus import add_knowledge_draft, load_knowledge_corpus
from ai_incident_investigator.knowledge.documents import KnowledgeDocument
from ai_incident_investigator.knowledge.loader import CorpusError
from scripts import add_knowledge_draft as cli

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures" / "knowledge"
pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="Draft intake requires POSIX file locking"
)


@pytest.fixture
def catalog_path(tmp_path: Path) -> Path:
    path = tmp_path / "knowledge" / "catalog.json"
    path.parent.mkdir()
    path.write_text('{"schema_version": 2, "include_runbooks": false}\n', encoding="utf-8")
    return path


def register(
    root: Path, source: Path, *, document_id: str = "deployment-notes"
) -> KnowledgeDocument:
    return add_knowledge_draft(
        root,
        source,
        document_id=document_id,
        title="Deployment notes",
        document_type="deployment",
        service="order-service",
        environment="local",
        owner="project-maintainer",
    )


def test_cli_registers_draft_and_prints_reviewable_preview(
    tmp_path: Path,
    catalog_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "My Deployment Notes.MD"
    content = b"# Deployment notes\r\n\r\n## Checks\r\nInspect logs.\r\n"
    source.write_bytes(content)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "add_knowledge_draft.py",
            str(source),
            "--root",
            str(tmp_path),
            "--id",
            "deployment-notes",
            "--title",
            "Deployment notes",
            "--type",
            "deployment",
            "--service",
            "order-service",
            "--environment",
            "local",
            "--owner",
            "project-maintainer",
        ],
    )

    cli.main()

    preview = KnowledgeDocument.model_validate_json(capsys.readouterr().out)
    metadata = preview.metadata
    assert metadata.file == "knowledge/deployment-notes.md"
    assert metadata.status == "draft"
    assert metadata.version == 1
    assert metadata.reviewed_by is None
    assert metadata.applicability == ()
    assert preview.source_sha256 == sha256(content).hexdigest()
    assert (tmp_path / metadata.file).read_bytes() == source.read_bytes() == content
    catalog = json.loads(catalog_path.read_bytes())
    assert catalog["documents"] == [metadata.model_dump(mode="json")]
    assert load_knowledge_corpus(tmp_path) == ()
    assert load_knowledge_corpus(tmp_path, include_drafts=True) == (preview,)


@pytest.mark.document_conversion
@pytest.mark.parametrize("filename", ["service-overview.html", "text-native.pdf"])
def test_registers_existing_conversion_fixtures(
    tmp_path: Path, catalog_path: Path, filename: str
) -> None:
    pytest.importorskip("docling")
    source = FIXTURES / filename
    preview = register(tmp_path, source)

    assert (tmp_path / preview.metadata.file).read_bytes() == source.read_bytes()
    assert preview.source_sha256 == sha256(source.read_bytes()).hexdigest()
    assert preview.blocks
    assert load_knowledge_corpus(tmp_path, include_drafts=True) == (preview,)


def test_rejects_id_already_in_imported_runbooks(tmp_path: Path, catalog_path: Path) -> None:
    catalog_path.write_text('{"schema_version": 2, "documents": []}\n', encoding="utf-8")
    legacy = tmp_path / "runbooks"
    legacy.mkdir()
    (legacy / "catalog.json").write_bytes((PROJECT_ROOT / "runbooks" / "catalog.json").read_bytes())
    original = catalog_path.read_bytes()

    with pytest.raises(CorpusError, match="IDs must be unique"):
        register(tmp_path, FIXTURES / "formatting.md", document_id="payment-timeout")

    assert catalog_path.read_bytes() == original
    assert list(catalog_path.parent.iterdir()) == [catalog_path]


def test_rejects_unlisted_destination_without_overwriting_it(
    tmp_path: Path, catalog_path: Path
) -> None:
    destination = catalog_path.parent / "deployment-notes.md"
    destination.write_bytes(b"Unlisted file")
    original = catalog_path.read_bytes()

    with pytest.raises(CorpusError, match="destination already exists"):
        register(tmp_path, FIXTURES / "formatting.md")

    assert catalog_path.read_bytes() == original
    assert destination.read_bytes() == b"Unlisted file"


@pytest.mark.parametrize("content", [b"", b"\xff"])
def test_invalid_source_leaves_catalog_unchanged(
    tmp_path: Path, catalog_path: Path, content: bytes
) -> None:
    source = tmp_path / "invalid.md"
    source.write_bytes(content)
    original = catalog_path.read_bytes()

    with pytest.raises(CorpusError, match="is empty|Cannot prepare document"):
        register(tmp_path, source)

    assert catalog_path.read_bytes() == original
    assert list(catalog_path.parent.iterdir()) == [catalog_path]


def test_catalog_write_failure_removes_new_source(
    tmp_path: Path, catalog_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = catalog_path.read_bytes()

    def fail_replace(source: Path, destination: Path) -> None:
        raise OSError("simulated catalog write failure")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(CorpusError, match="simulated catalog write failure"):
        register(tmp_path, FIXTURES / "formatting.md")

    assert catalog_path.read_bytes() == original
    assert list(catalog_path.parent.iterdir()) == [catalog_path]


def test_concurrent_intake_keeps_both_entries(tmp_path: Path, catalog_path: Path) -> None:
    source = FIXTURES / "formatting.md"
    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(register, tmp_path, source, document_id="first")
        second = executor.submit(register, tmp_path, source, document_id="second")

    assert load_knowledge_corpus(tmp_path, include_drafts=True) == (first.result(), second.result())
