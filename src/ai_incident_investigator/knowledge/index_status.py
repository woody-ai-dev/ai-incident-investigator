import os
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from ai_incident_investigator.knowledge.corpus import load_knowledge_corpus
from ai_incident_investigator.knowledge.documents import Sha256
from ai_incident_investigator.knowledge.embeddings import OpenAIEmbedder
from ai_incident_investigator.knowledge.models import Identifier, KnowledgeModel
from ai_incident_investigator.knowledge.retrieval_chunks import (
    DEFAULT_POLICY,
    ChunkingPolicy,
    prepare_corpus_chunks,
)
from ai_incident_investigator.knowledge.vector_index import (
    CollectionState,
    inspect_knowledge_collection,
    knowledge_collection_name,
)

if TYPE_CHECKING:
    from qdrant_client import QdrantClient

DEFAULT_QDRANT_URL = "http://127.0.0.1:6333"


class IndexStatusUnavailable(RuntimeError):
    """The library cannot connect to the configured index for inspection."""


class SnapshotDocument(KnowledgeModel):
    id: Identifier
    version: int
    review_status: Literal["draft", "approved"]
    source_sha256: Sha256


class SnapshotStatus(KnowledgeModel):
    schema_version: Literal[1] = 1
    mode: Literal["approved", "preview"]
    status: Literal["empty"] | CollectionState
    collection: str | None
    chunk_count: int
    indexed_point_count: int | None
    documents: tuple[SnapshotDocument, ...]


def read_index_status(
    root: Path,
    connect: Callable[[], AbstractContextManager["QdrantClient"]],
    *,
    include_drafts: bool = False,
    policy: ChunkingPolicy = DEFAULT_POLICY,
) -> SnapshotStatus:
    documents = load_knowledge_corpus(root, include_drafts=include_drafts)
    chunks = prepare_corpus_chunks(documents, include_drafts=include_drafts, policy=policy)
    collection = None
    status: Literal["empty"] | CollectionState = "empty"
    indexed_point_count = None
    if chunks:
        spec = OpenAIEmbedder.spec
        collection = knowledge_collection_name(chunks, spec, include_drafts=include_drafts)
        with connect() as connection:
            inspection = inspect_knowledge_collection(
                connection, collection, spec, expected_point_count=len(chunks)
            )
        status = inspection.status
        indexed_point_count = inspection.indexed_point_count

    return SnapshotStatus(
        mode="preview" if include_drafts else "approved",
        status=status,
        collection=collection,
        chunk_count=len(chunks),
        indexed_point_count=indexed_point_count,
        documents=tuple(
            SnapshotDocument(
                id=document.metadata.id,
                version=document.metadata.version,
                review_status=document.metadata.status,
                source_sha256=document.source_sha256,
            )
            for document in documents
        ),
    )


@contextmanager
def connect_to_knowledge_index() -> Iterator["QdrantClient"]:
    try:
        from qdrant_client import QdrantClient
        from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse
    except ImportError as exc:
        raise IndexStatusUnavailable("Index status requires the retrieval extra.") from exc

    try:
        try:
            client = QdrantClient(
                url=os.getenv("QDRANT_URL") or DEFAULT_QDRANT_URL,
                api_key=os.getenv("QDRANT_API_KEY") or None,
                timeout=5,
                check_compatibility=False,
            )
        except ValueError as exc:
            raise IndexStatusUnavailable("The Qdrant client configuration is invalid.") from exc
        with closing(client) as connection:
            yield connection
    except (ResponseHandlingException, UnexpectedResponse) as exc:
        raise IndexStatusUnavailable(
            "Could not check the index. Check the Qdrant service and credentials."
        ) from exc
