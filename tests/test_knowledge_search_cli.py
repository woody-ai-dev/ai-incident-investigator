import json
import runpy
import sys
from collections.abc import Sequence
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path
from typing import NoReturn

import pytest

pytestmark = pytest.mark.skipif(
    find_spec("qdrant_client") is None, reason="Requires the retrieval extra"
)
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "search_knowledge.py"


@pytest.fixture
def empty_root(tmp_path: Path) -> Path:
    directory = tmp_path / "knowledge"
    directory.mkdir()
    (directory / "catalog.json").write_text(
        json.dumps({"schema_version": 2, "include_runbooks": False, "documents": []})
    )
    return tmp_path


def invoke(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), *args])
    runpy.run_path(str(SCRIPT), run_name="__main__")


@pytest.mark.parametrize("command", ["index", "search", "context", "status"])
def test_empty_corpus_needs_no_provider_or_database(
    command: str,
    empty_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import openai
    import qdrant_client

    def forbidden(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("Empty corpus must not create external clients")

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(openai, "OpenAI", forbidden)
    monkeypatch.setattr(qdrant_client, "QdrantClient", forbidden)

    extra = (
        ("--query", "heap", "--service", "order-service", "--environment", "local")
        if command in ("search", "context")
        else ()
    )
    invoke(monkeypatch, command, "--root", str(empty_root), *extra)
    result = json.loads(capsys.readouterr().out)

    assert result["mode"] == "approved"
    assert result["chunk_count"] == 0
    assert result["collection"] is None

    if command == "status":
        assert result["status"] == "empty"
        assert result["indexed_point_count"] is None
        assert result["documents"] == []
        return

    assert result["embedding_total_tokens"] == 0
    if command == "search":
        assert result["hits"] == []
    elif command == "context":
        assembly = result["assembly"]
        assert assembly["context"]["chunks"] == []
        assert assembly["context"]["mode"] == "approved"
        assert assembly["omitted"] == []
        assert assembly["payload_bytes"] == len(
            json.dumps(assembly["context"], ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
        )


@pytest.mark.parametrize("limit", ["63", "6001", "invalid"])
def test_invalid_budget_returns_usage_error(
    limit: str, empty_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(SystemExit) as error:
        invoke(monkeypatch, "index", "--root", str(empty_root), "--max-characters", limit)

    assert error.value.code == 2


def test_missing_corpus_returns_operation_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as error:
        invoke(monkeypatch, "index", "--root", str(tmp_path / "missing"))

    assert error.value.code == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "Knowledge operation failed" in output.err


@pytest.mark.parametrize(
    ("flag", "value"),
    [
        ("--context-max-bytes", "511"),
        ("--context-max-bytes", "24001"),
        ("--context-max-chunks", "0"),
        ("--context-max-chunks", "21"),
    ],
)
def test_context_policy_is_validated_before_loading_corpus(
    flag: str, value: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(SystemExit) as error:
        invoke(
            monkeypatch,
            "context",
            "--root",
            str(tmp_path / "missing"),
            "--query",
            "heap",
            "--service",
            "order-service",
            "--environment",
            "local",
            flag,
            value,
        )

    assert error.value.code == 2


@pytest.fixture
def approved_root(empty_root: Path) -> Path:
    metadata = {
        "id": "cli-example",
        "title": "Heap checks",
        "document_type": "runbook",
        "service": "order-service",
        "environment": "local",
        "owner": "fixture-owner",
        "version": 1,
        "status": "approved",
        "reviewed_by": "fixture-reviewer",
        "file": "knowledge/example.md",
    }
    (empty_root / "knowledge/catalog.json").write_text(
        json.dumps({"schema_version": 2, "include_runbooks": False, "documents": [metadata]})
    )
    (empty_root / "knowledge/example.md").write_text("Inspect heap observations.")
    return empty_root


def test_cli_indexes_and_searches_with_real_qdrant_local(
    approved_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import qdrant_client

    from ai_incident_investigator.knowledge import embeddings

    class FixtureEmbedder:
        spec = embeddings.EmbeddingSpec(provider="fixture", model="fixture", dimensions=3)
        total_tokens = 0

        def embed(self, texts: Sequence[str]) -> list[list[float]]:
            return [[1.0, 0.0, 1.0] for _ in texts]

    connection = qdrant_client.QdrantClient(":memory:")
    try:
        with monkeypatch.context() as patch:
            patch.setenv("OPENAI_API_KEY", "fixture-only")
            patch.setattr(qdrant_client, "QdrantClient", lambda **kwargs: connection)
            patch.setattr(connection, "close", lambda: None)
            patch.setattr(embeddings, "OpenAIEmbedder", lambda provider: FixtureEmbedder())

            invoke(monkeypatch, "index", "--root", str(approved_root))
            indexed = json.loads(capsys.readouterr().out)

            invoke(
                monkeypatch,
                "search",
                "--root",
                str(approved_root),
                "--query",
                "heap",
                "--service",
                "order-service",
                "--environment",
                "local",
            )
            searched = json.loads(capsys.readouterr().out)

            assert indexed["collection"] == searched["collection"]
            assert searched["hits"][0]["chunk"]["document"]["id"] == "cli-example"
            assert searched["embedding_total_tokens"] == 0

            invoke(
                monkeypatch,
                "context",
                "--root",
                str(approved_root),
                "--query",
                "heap",
                "--service",
                "order-service",
                "--environment",
                "local",
                "--context-max-chunks",
                "1",
            )
            assembled = json.loads(capsys.readouterr().out)

            assert assembled["collection"] == indexed["collection"]
            assert "hits" not in assembled
            context = assembled["assembly"]["context"]
            assert context["chunks"] == searched["hits"]
            assert context["mode"] == "approved"
            assert assembled["assembly"]["payload_bytes"] <= 12000
            assert assembled["assembly"]["omitted"] == []
    finally:
        connection.close()


def test_status_checks_current_snapshot_without_provider_or_writes(
    approved_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import openai
    import qdrant_client
    from qdrant_client import models

    from ai_incident_investigator.knowledge.corpus import load_knowledge_corpus
    from ai_incident_investigator.knowledge.embeddings import OpenAIEmbedder
    from ai_incident_investigator.knowledge.retrieval_chunks import prepare_corpus_chunks
    from ai_incident_investigator.knowledge.vector_index import QdrantKnowledgeIndex

    class FixtureEmbedder:
        spec = OpenAIEmbedder.spec

        def embed(self, texts: Sequence[str]) -> list[list[float]]:
            return [[1.0, *([0.0] * (self.spec.dimensions - 1))] for _ in texts]

    def forbidden(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("Index status must not initialize an embedding provider")

    connection = qdrant_client.QdrantClient(":memory:")
    index = QdrantKnowledgeIndex(connection, FixtureEmbedder())
    chunks = prepare_corpus_chunks(load_knowledge_corpus(approved_root))
    preview_collection = index.build(chunks, include_drafts=True)
    collection = index.collection_name(chunks)
    source = approved_root / "knowledge/example.md"

    def read_status(*args: str) -> dict[str, object]:
        invoke(monkeypatch, "status", "--root", str(approved_root), *args)
        result: dict[str, object] = json.loads(capsys.readouterr().out)
        return result

    try:
        with monkeypatch.context() as patch:
            patch.delenv("OPENAI_API_KEY", raising=False)
            patch.setattr(openai, "OpenAI", forbidden)
            patch.setattr(OpenAIEmbedder, "__init__", forbidden)
            patch.setattr(qdrant_client, "QdrantClient", lambda **kwargs: connection)
            patch.setattr(connection, "close", lambda: None)

            assert read_status() == {
                "schema_version": 1,
                "mode": "approved",
                "status": "missing",
                "collection": collection,
                "chunk_count": 1,
                "indexed_point_count": None,
                "documents": [
                    {
                        "id": "cli-example",
                        "version": 1,
                        "review_status": "approved",
                        "source_sha256": sha256(source.read_bytes()).hexdigest(),
                    }
                ],
            }
            assert not connection.collection_exists(collection)
            preview = read_status("--include-drafts")
            assert preview["mode"] == "preview"
            assert preview["collection"] == preview_collection
            assert preview["status"] == "ready"

            connection.create_collection(
                collection, vectors_config=models.VectorParams(size=3, distance=models.Distance.DOT)
            )
            incompatible = read_status()
            assert incompatible["status"] == "incompatible"
            assert incompatible["indexed_point_count"] is None
            connection.delete_collection(collection)
            connection.create_collection(
                collection,
                vectors_config=models.VectorParams(
                    size=FixtureEmbedder.spec.dimensions, distance=models.Distance.COSINE
                ),
            )
            incomplete = read_status()
            assert incomplete["status"] == "incomplete"
            assert incomplete["indexed_point_count"] == connection.count(collection).count == 0

            assert index.build(chunks) == collection
            ready = read_status()
            assert ready["status"] == "ready"
            assert ready["indexed_point_count"] == ready["chunk_count"] == 1

            source.write_text("Inspect the latest heap observations.")
            changed = read_status()
            assert changed["status"] == "missing"
            assert changed["collection"] != collection
            assert connection.count(collection).count == 1
    finally:
        connection.close()


def test_status_reports_qdrant_failure_separately_from_missing_index(
    approved_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import qdrant_client
    from qdrant_client.http.exceptions import ResponseHandlingException

    def unavailable(*args: object, **kwargs: object) -> NoReturn:
        raise ResponseHandlingException(OSError("fixture connection failed"))

    monkeypatch.setattr(qdrant_client, "QdrantClient", unavailable)
    with pytest.raises(SystemExit) as error:
        invoke(monkeypatch, "status", "--root", str(approved_root))

    assert error.value.code == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "Qdrant request failed" in output.err
