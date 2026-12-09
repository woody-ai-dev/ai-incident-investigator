import json
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from scripts import prepare_knowledge as cli


@pytest.fixture
def corpus_root(tmp_path: Path) -> Path:
    knowledge = tmp_path / "knowledge"
    knowledge.mkdir()
    document_ids = ("approved-notes", "deployment-notes", "other-draft")
    documents = [
        {
            "id": document_id,
            "title": document_id,
            "document_type": "deployment",
            "service": "order-service",
            "environment": "local",
            "owner": "maintainer",
            "version": 1,
            "status": "approved" if document_id == "approved-notes" else "draft",
            "reviewed_by": "reviewer" if document_id == "approved-notes" else None,
            "file": f"knowledge/{document_id}.md",
        }
        for document_id in document_ids
    ]
    (knowledge / "catalog.json").write_text(
        json.dumps({"schema_version": 2, "include_runbooks": False, "documents": documents}),
        encoding="utf-8",
    )
    for document_id in document_ids:
        (knowledge / f"{document_id}.md").write_text("# Notes\n\nInspect logs.\n", encoding="utf-8")
    return tmp_path


def invoke(monkeypatch: pytest.MonkeyPatch, root: Path, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["prepare_knowledge.py", "--root", str(root), *args])
    cli.main()


def test_single_draft_uses_the_same_chunks_as_full_preview(
    corpus_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    invoke(monkeypatch, corpus_root)
    approved = json.loads(capsys.readouterr().out)
    invoke(monkeypatch, corpus_root, "--include-drafts")
    full_preview = json.loads(capsys.readouterr().out)
    invoke(monkeypatch, corpus_root, "--draft", "deployment-notes")
    selected = json.loads(capsys.readouterr().out)

    assert approved["mode"] == "approved"
    assert {chunk["document"]["id"] for chunk in approved["chunks"]} == {"approved-notes"}
    assert full_preview["document_count"] == 3
    assert selected["schema_version"] == full_preview["schema_version"]
    assert selected["mode"] == full_preview["mode"] == "preview"
    assert selected["policy"] == full_preview["policy"]
    assert selected["document_count"] == 1
    assert selected["chunk_count"] == len(selected["chunks"]) > 0
    assert selected["chunks"] == [
        chunk for chunk in full_preview["chunks"] if chunk["document"]["id"] == "deployment-notes"
    ]


def test_single_draft_reads_current_source_even_if_other_sources_are_missing(
    corpus_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    knowledge = corpus_root / "knowledge"
    (knowledge / "other-draft.md").unlink()
    (knowledge / "approved-notes.md").unlink()
    catalogue = knowledge / "catalog.json"
    original = catalogue.read_bytes()
    source = knowledge / "deployment-notes.md"
    updated = b"# Notes\n\nInspect the deployment record.\n"
    source.write_bytes(updated)

    invoke(monkeypatch, corpus_root, "--draft", "deployment-notes")

    chunks = json.loads(capsys.readouterr().out)["chunks"]
    assert any("Inspect the deployment record." in chunk["content"] for chunk in chunks)
    assert {chunk["source_sha256"] for chunk in chunks} == {sha256(updated).hexdigest()}
    assert source.read_bytes() == updated
    assert catalogue.read_bytes() == original


@pytest.mark.parametrize(
    ("args", "exit_code", "message"),
    [
        (("--draft", "missing"), 1, "Unknown knowledge document: missing"),
        (("--draft", "approved-notes"), 1, "Knowledge document is not a draft: approved-notes"),
        (("--draft", "deployment-notes", "--include-drafts"), 2, "not allowed with argument"),
    ],
)
def test_rejects_invalid_selection(
    corpus_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: tuple[str, ...],
    exit_code: int,
    message: str,
) -> None:
    with pytest.raises(SystemExit) as error:
        invoke(monkeypatch, corpus_root, *args)

    assert error.value.code == exit_code
    output = capsys.readouterr()
    assert output.out == ""
    assert message in output.err


def test_rejects_a_selected_draft_that_cannot_be_chunked(
    corpus_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = corpus_root / "knowledge" / "deployment-notes.md"
    source.write_text(f"# Notes\n\n```text\n{'x' * 80}\n```\n", encoding="utf-8")

    with pytest.raises(SystemExit) as error:
        invoke(monkeypatch, corpus_root, "--draft", "deployment-notes", "--max-characters", "64")

    assert error.value.code == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "exceeds 64 characters" in output.err
