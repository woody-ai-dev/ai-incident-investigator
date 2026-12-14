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
from ai_incident_investigator.knowledge.embeddings import EmbeddingError, OpenAIEmbedder
from ai_incident_investigator.knowledge.index_status import DEFAULT_QDRANT_URL, read_index_status
from ai_incident_investigator.knowledge.loader import CorpusError
from ai_incident_investigator.knowledge.retrieval_chunks import (
    DEFAULT_POLICY,
    ChunkingError,
    ChunkingPolicy,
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
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _qdrant_connection(url: str) -> QdrantClient:
    return QdrantClient(url=url, api_key=os.getenv("QDRANT_API_KEY") or None, timeout=10)


def main() -> None:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", type=Path, default=PROJECT_ROOT)
    common.add_argument(
        "--include-drafts", action="store_true", help="Use a separate preview index."
    )
    common.add_argument("--max-characters", type=int, default=DEFAULT_POLICY.max_characters)
    common.add_argument("--qdrant-url", default=os.getenv("QDRANT_URL", DEFAULT_QDRANT_URL))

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
        if args.command == "status":
            status = read_index_status(
                args.root,
                lambda: closing(_qdrant_connection(args.qdrant_url)),
                include_drafts=args.include_drafts,
                policy=policy,
            )
            print(status.model_dump_json(indent=2))
            return

        documents = load_knowledge_corpus(args.root, include_drafts=args.include_drafts)
        chunks = prepare_corpus_chunks(documents, include_drafts=args.include_drafts, policy=policy)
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
