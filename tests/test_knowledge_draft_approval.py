import json
import os
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from ai_incident_investigator.knowledge.corpus import approve_knowledge_draft, load_knowledge_corpus
from ai_incident_investigator.knowledge.documents import KnowledgeMetadata
from ai_incident_investigator.knowledge.loader import CorpusError
from scripts import approve_knowledge_draft as approve_cli
from scripts import prepare_knowledge as prepare_cli

DOCUMENT_ID = "deployment-notes"
SOURCE = b"# Deployment notes\n\nInspect the deployment record.\n"
pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="Draft approval requires POSIX file locking"
)


@pytest.fixture
def catalog(tmp_path: Path) -> Path:
    path = tmp_path / "knowledge/catalog.json"
    path.parent.mkdir()
    path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "include_runbooks": False,
                "documents": [
                    {
                        "id": DOCUMENT_ID,
                        "file": f"knowledge/{DOCUMENT_ID}.md",
                        "title": "Deployment notes",
                        "document_type": "deployment",
                        "service": "order-service",
                        "environment": "local",
                        "owner": "maintainer",
                        "version": 2,
                        "status": "draft",
                        "applicability": [],
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (path.parent / f"{DOCUMENT_ID}.md").write_bytes(SOURCE)
    return path


@pytest.fixture
def fingerprint(
    tmp_path: Path,
    catalog: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> str:
    monkeypatch.setattr(
        sys, "argv", ["prepare_knowledge.py", "--root", str(tmp_path), "--draft", DOCUMENT_ID]
    )
    prepare_cli.main()
    output = json.loads(capsys.readouterr().out)
    value = output["review_fingerprint"]
    assert isinstance(value, str)
    return value


def test_approves_reviewed_version_and_preserves_reference_only_scope(
    tmp_path: Path,
    catalog: Path,
    fingerprint: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert load_knowledge_corpus(tmp_path) == ()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "approve_knowledge_draft.py",
            DOCUMENT_ID,
            "--root",
            str(tmp_path),
            "--review-fingerprint",
            fingerprint,
            "--reviewed-by",
            "Reviewer Name",
        ],
    )

    approve_cli.main()

    metadata = KnowledgeMetadata.model_validate_json(capsys.readouterr().out)
    assert metadata.status == "approved"
    assert metadata.reviewed_by == "Reviewer Name"
    assert metadata.version == 2
    assert metadata.applicability == ()
    assert metadata.source_review is not None
    assert metadata.source_review.source_sha256 == sha256(SOURCE).hexdigest()
    (document,) = load_knowledge_corpus(tmp_path)
    assert document.metadata == metadata
    assert (tmp_path / metadata.file).read_bytes() == SOURCE
    assert json.loads(catalog.read_bytes())["documents"] == [metadata.model_dump(mode="json")]
    with pytest.raises(CorpusError, match="Knowledge document is not a draft"):
        approve_knowledge_draft(
            tmp_path, DOCUMENT_ID, expected_fingerprint=fingerprint, reviewed_by="Another Reviewer"
        )
    assert load_knowledge_corpus(tmp_path) == (document,)


def test_custom_chunk_budget_does_not_issue_an_approval_fingerprint(
    tmp_path: Path,
    catalog: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "prepare_knowledge.py",
            "--root",
            str(tmp_path),
            "--draft",
            DOCUMENT_ID,
            "--max-characters",
            "128",
        ],
    )
    prepare_cli.main()
    output = json.loads(capsys.readouterr().out)
    assert output["chunks"]
    assert "review_fingerprint" not in output


@pytest.mark.parametrize("change", ["source", "version", "applicability"])
def test_refuses_stale_review_without_writing(
    tmp_path: Path, catalog: Path, fingerprint: str, change: str
) -> None:
    alter_document(catalog, change)
    before = catalog.read_bytes()

    with pytest.raises(CorpusError, match="Draft preview no longer matches"):
        approve_knowledge_draft(
            tmp_path, DOCUMENT_ID, expected_fingerprint=fingerprint, reviewed_by="Reviewer Name"
        )

    assert catalog.read_bytes() == before
    assert load_knowledge_corpus(tmp_path) == ()


@pytest.mark.parametrize(
    ("change", "message"),
    [("source", "Approved source has changed"), ("applicability", "fingerprint does not match")],
)
def test_approved_corpus_refuses_changed_source_or_metadata(
    tmp_path: Path, catalog: Path, fingerprint: str, change: str, message: str
) -> None:
    approve_knowledge_draft(
        tmp_path, DOCUMENT_ID, expected_fingerprint=fingerprint, reviewed_by="Reviewer Name"
    )
    alter_document(catalog, change)

    with pytest.raises(CorpusError, match=message):
        load_knowledge_corpus(tmp_path)


def alter_document(catalog: Path, change: str) -> None:
    if change == "source":
        (catalog.parent / f"{DOCUMENT_ID}.md").write_bytes(SOURCE + b"Another line.\n")
        return
    data = json.loads(catalog.read_bytes())
    data["documents"][0][change] = 3 if change == "version" else [{"kind": "collection_gap"}]
    catalog.write_text(json.dumps(data), encoding="utf-8")


def test_failed_catalog_replacement_leaves_draft_unchanged(
    tmp_path: Path, catalog: Path, fingerprint: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = catalog.read_bytes()

    def fail_replace(source: Path, destination: Path) -> None:
        raise OSError("simulated catalog write failure")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(CorpusError, match="simulated catalog write failure"):
        approve_knowledge_draft(
            tmp_path, DOCUMENT_ID, expected_fingerprint=fingerprint, reviewed_by="Reviewer Name"
        )

    assert catalog.read_bytes() == original
    assert sorted(path.name for path in catalog.parent.iterdir()) == [
        "catalog.json",
        f"{DOCUMENT_ID}.md",
    ]
