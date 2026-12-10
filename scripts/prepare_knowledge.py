import argparse
import json
from pathlib import Path

from pydantic import ValidationError

from ai_incident_investigator.knowledge.corpus import load_knowledge_corpus, load_knowledge_draft
from ai_incident_investigator.knowledge.documents import ExtractionError
from ai_incident_investigator.knowledge.loader import CorpusError
from ai_incident_investigator.knowledge.retrieval_chunks import (
    DEFAULT_POLICY,
    ChunkingError,
    ChunkingPolicy,
    prepare_corpus_chunks,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare local knowledge retrieval chunks.")
    parser.add_argument("--root", type=Path, default=PROJECT_ROOT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--include-drafts", action="store_true", help="Preview the whole corpus, including drafts."
    )
    mode.add_argument("--draft", metavar="ID", help="Preview only the specified draft.")
    parser.add_argument("--max-characters", type=int, default=DEFAULT_POLICY.max_characters)
    args = parser.parse_args()

    try:
        policy = ChunkingPolicy(max_characters=args.max_characters)
    except ValidationError:
        parser.error("--max-characters must be between 64 and 6000")

    preview = args.include_drafts or args.draft is not None
    try:
        if args.draft is None:
            documents = load_knowledge_corpus(args.root, include_drafts=args.include_drafts)
        else:
            documents = (load_knowledge_draft(args.root, args.draft),)
        chunks = prepare_corpus_chunks(documents, include_drafts=preview, policy=policy)
    except (CorpusError, ChunkingError) as exc:
        detail = f" ({exc.__cause__})" if isinstance(exc.__cause__, ExtractionError) else ""
        parser.exit(status=1, message=f"Knowledge preparation failed: {exc}{detail}\n")

    payload = {
        "schema_version": 1,
        "mode": "preview" if preview else "approved",
        "policy": policy.model_dump(mode="json"),
        "document_count": len(documents),
        "chunk_count": len(chunks),
        "chunks": [chunk.model_dump(mode="json") for chunk in chunks],
    }
    if args.draft is not None and policy == DEFAULT_POLICY:
        (draft,) = documents
        payload["review_fingerprint"] = draft.metadata.review_fingerprint(draft.source_sha256)

    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
