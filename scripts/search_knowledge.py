import argparse
import json
import os
from contextlib import closing
from pathlib import Path

from openai import OpenAI
from pydantic import ValidationError
from qdrant_client import QdrantClient
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from ai_incident_investigator.knowledge.corpus import load_knowledge_corpus
from ai_incident_investigator.knowledge.documents import KnowledgeDocument
from ai_incident_investigator.knowledge.embeddings import EmbeddingError, OpenAIEmbedder
from ai_incident_investigator.knowledge.loader import CorpusError
from ai_incident_investigator.knowledge.retrieval_chunks import (
    DEFAULT_POLICY,
    ChunkingError,
    ChunkingPolicy,
    RetrievalChunk,
    prepare_corpus_chunks,
)
from ai_incident_investigator.knowledge.retrieval_context import (
    DEFAULT_CONTEXT_POLICY,
    ContextError,
    ContextPolicy,
    assemble_context,
)
from ai_incident_investigator.knowledge.vector_index import (
    KnowledgeIndexError,
    QdrantKnowledgeIndex,
    SearchHit,
    SearchRequest,
    inspect_knowledge_collection,
    knowledge_collection_name,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _qdrant_connection(url: str) -> QdrantClient:
    return QdrantClient(url=url, api_key=os.getenv("QDRANT_API_KEY") or None, timeout=10)


def _index_status(
    documents: tuple[KnowledgeDocument, ...],
    chunks: tuple[RetrievalChunk, ...],
    *,
    include_drafts: bool,
    qdrant_url: str,
) -> dict[str, object]:
    output: dict[str, object] = {
        "schema_version": 1,
        "mode": "preview" if include_drafts else "approved",
        "status": "empty",
        "collection": None,
        "chunk_count": len(chunks),
        "indexed_point_count": None,
        "documents": [
            {
                "id": document.metadata.id,
                "version": document.metadata.version,
                "review_status": document.metadata.status,
                "source_sha256": document.source_sha256,
            }
            for document in documents
        ],
    }
    if chunks:
        spec = OpenAIEmbedder.spec
        collection = knowledge_collection_name(chunks, spec, include_drafts=include_drafts)
        with closing(_qdrant_connection(qdrant_url)) as connection:
            inspection = inspect_knowledge_collection(
                connection, collection, spec, expected_point_count=len(chunks)
            )
        output["collection"] = collection
        output.update(inspection.model_dump(mode="json"))
    return output


def main() -> None:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", type=Path, default=PROJECT_ROOT)
    common.add_argument(
        "--include-drafts", action="store_true", help="Use a separate preview index."
    )
    common.add_argument("--max-characters", type=int, default=DEFAULT_POLICY.max_characters)
    common.add_argument("--qdrant-url", default=os.getenv("QDRANT_URL", "http://127.0.0.1:6333"))

    parser = argparse.ArgumentParser(
        description="Index, inspect, search, or assemble curated knowledge."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("index", parents=[common])
    commands.add_parser(
        "status", parents=[common], help="Inspect the current index without writes."
    )

    for name in ("search", "context"):
        command = commands.add_parser(name, parents=[common])
        command.add_argument("--query", required=True)
        command.add_argument("--service", required=True)
        command.add_argument("--environment", required=True)
        command.add_argument("--limit", type=int, default=5)
        if name == "context":
            command.add_argument(
                "--context-max-bytes", type=int, default=DEFAULT_CONTEXT_POLICY.max_bytes
            )
            command.add_argument(
                "--context-max-chunks", type=int, default=DEFAULT_CONTEXT_POLICY.max_chunks
            )

    args = parser.parse_args()
    try:
        policy = ChunkingPolicy(max_characters=args.max_characters)
        request = (
            SearchRequest(
                text=args.query,
                service=args.service,
                environment=args.environment,
                limit=args.limit,
            )
            if args.command in ("search", "context")
            else None
        )
        context_policy = (
            ContextPolicy(max_bytes=args.context_max_bytes, max_chunks=args.context_max_chunks)
            if args.command == "context"
            else None
        )
    except ValidationError:
        parser.error("Invalid chunk/context budget, query, scope, or result limit")

    try:
        documents = load_knowledge_corpus(args.root, include_drafts=args.include_drafts)
        chunks = prepare_corpus_chunks(documents, include_drafts=args.include_drafts, policy=policy)
        if args.command == "status":
            status = _index_status(
                documents, chunks, include_drafts=args.include_drafts, qdrant_url=args.qdrant_url
            )
            print(json.dumps(status, ensure_ascii=False, indent=2))
            return

        mode = "preview" if args.include_drafts else "approved"
        output: dict[str, object] = {
            "schema_version": 1,
            "mode": mode,
            "chunk_count": len(chunks),
            "collection": None,
            "embedding_total_tokens": 0,
        }

        hits: tuple[SearchHit, ...] = ()
        if args.command == "search":
            output["hits"] = []

        scoped = request is None or any(
            chunk.document.service == request.service
            and chunk.document.environment == request.environment
            for chunk in chunks
        )
        if chunks and scoped:
            api_key = os.getenv("OPENAI_API_KEY", "").strip()
            if not api_key:
                parser.error("OPENAI_API_KEY is required for embedding operations")

            with (
                closing(_qdrant_connection(args.qdrant_url)) as connection,
                OpenAI(api_key=api_key, timeout=20, max_retries=2) as provider,
            ):
                embedder = OpenAIEmbedder(provider)
                index = QdrantKnowledgeIndex(connection, embedder)
                if request is None:
                    output["collection"] = index.build(chunks, include_drafts=args.include_drafts)
                else:
                    hits = index.search(chunks, request, include_drafts=args.include_drafts)
                    if args.command == "search":
                        output["hits"] = [hit.model_dump(mode="json") for hit in hits]
                    output["collection"] = index.collection_name(
                        chunks, include_drafts=args.include_drafts
                    )
                output["embedding_total_tokens"] = embedder.total_tokens

        if context_policy is not None:
            assert request is not None
            output["assembly"] = assemble_context(
                request, hits, policy=context_policy, include_drafts=args.include_drafts
            ).model_dump(mode="json")
    except (CorpusError, ChunkingError, EmbeddingError, KnowledgeIndexError, ContextError) as exc:
        parser.exit(status=1, message=f"Knowledge operation failed: {exc}\n")
    except (ResponseHandlingException, UnexpectedResponse):
        parser.exit(status=1, message="Qdrant request failed; check the service and credentials\n")

    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
