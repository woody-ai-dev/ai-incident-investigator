import json
import os
from hashlib import sha256
from pathlib import Path, PurePosixPath
from shutil import copymode
from tempfile import TemporaryDirectory

from pydantic import ValidationError

from ai_incident_investigator.knowledge.documents import (
    MAX_SOURCE_BYTES,
    ExtractionError,
    KnowledgeCatalog,
    KnowledgeDocument,
    KnowledgeMetadata,
)
from ai_incident_investigator.knowledge.extraction import (
    DocumentExtractor,
    LocalDocumentExtractor,
)
from ai_incident_investigator.knowledge.loader import CorpusError
from ai_incident_investigator.knowledge.models import RunbookCatalog

MAX_CATALOG_BYTES = 128 * 1024
MAX_CORPUS_BYTES = 50 * 1024 * 1024
CATALOG_PATH = "knowledge/catalog.json"


def _local_file(root: Path, relative: str) -> Path:
    path = root

    for part in PurePosixPath(relative).parts:
        path = path / part

        if path.is_symlink():
            raise CorpusError(f"Corpus paths must not contain symbolic links: {relative}")

    if not path.is_file():
        raise CorpusError(f"Corpus file does not exist: {relative}")

    return path


def _read_bytes(path: Path, *, limit: int) -> bytes:
    try:
        with path.open("rb") as source:
            content = source.read(limit + 1)
    except OSError as exc:
        raise CorpusError(f"Cannot read corpus file: {path.name}") from exc

    if len(content) > limit:
        raise CorpusError(f"Corpus file is too large: {path.name}")

    if not content:
        raise CorpusError(f"Corpus file is empty: {path.name}")

    return content


def _combined_catalog(root: Path, catalog: KnowledgeCatalog) -> KnowledgeCatalog:
    if not catalog.include_runbooks:
        return catalog

    runbooks = RunbookCatalog.model_validate_json(
        _read_bytes(
            _local_file(root, "runbooks/catalog.json"),
            limit=MAX_CATALOG_BYTES,
        )
    )
    imported = tuple(
        KnowledgeMetadata.model_validate(
            {
                **metadata.model_dump(),
                "document_type": "runbook",
                "file": f"runbooks/{metadata.file}",
            }
        )
        for metadata in runbooks.documents
    )
    return KnowledgeCatalog(
        schema_version=2,
        include_runbooks=False,
        documents=(*catalog.documents, *imported),
    )


def _load_metadata(root: Path) -> tuple[KnowledgeMetadata, ...]:
    try:
        catalog = _combined_catalog(
            root,
            KnowledgeCatalog.model_validate_json(
                _read_bytes(_local_file(root, CATALOG_PATH), limit=MAX_CATALOG_BYTES)
            ),
        )
    except ValidationError as exc:
        raise CorpusError("Invalid knowledge catalog") from exc

    return tuple(sorted(catalog.documents, key=lambda document: document.id))


def _extract_document(
    extractor: DocumentExtractor,
    metadata: KnowledgeMetadata,
    source: bytes,
) -> KnowledgeDocument:
    try:
        document = extractor.extract(metadata, source)
    except (ExtractionError, ValidationError) as exc:
        raise CorpusError(f"Cannot prepare document: {metadata.id}") from exc

    if document.metadata != metadata:
        raise CorpusError(f"Extractor changed document metadata: {metadata.id}")

    if document.source_sha256 != sha256(source).hexdigest():
        raise CorpusError(f"Extractor returned an invalid source hash: {metadata.id}")

    return document


def _read_document_source(root: Path, metadata: KnowledgeMetadata) -> bytes:
    return _read_bytes(_local_file(root, metadata.file), limit=MAX_SOURCE_BYTES)


def add_knowledge_draft(
    root: Path,
    source_path: Path,
    *,
    document_id: str,
    title: str,
    document_type: str,
    service: str,
    environment: str,
    owner: str,
) -> KnowledgeDocument:
    """Register a new reference-only draft and return its extracted preview."""
    try:
        import fcntl
    except ImportError as exc:
        raise CorpusError("Adding a knowledge draft requires a POSIX filesystem lock") from exc

    metadata = KnowledgeMetadata.model_validate(
        {
            "id": document_id,
            "title": title,
            "document_type": document_type,
            "service": service,
            "environment": environment,
            "owner": owner,
            "version": 1,
            "status": "draft",
            "reviewed_by": None,
            "applicability": [],
            "file": f"knowledge/{document_id}{source_path.suffix.lower()}",
        }
    )
    root = root.resolve()
    catalog_path = _local_file(root, CATALOG_PATH)
    if not source_path.is_file():
        raise CorpusError(f"Draft source must be a regular file: {source_path}")
    source = _read_bytes(source_path, limit=MAX_SOURCE_BYTES)
    document = _extract_document(LocalDocumentExtractor(), metadata, source)

    # Lock the directory so replacing catalog.json does not replace the lock.
    try:
        directory_fd = os.open(catalog_path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(directory_fd, fcntl.LOCK_EX)
            _publish_draft(root, catalog_path, metadata, source)
        finally:
            os.close(directory_fd)
    except OSError as exc:
        raise CorpusError(f"Cannot save knowledge draft: {exc}") from exc
    return document


def _publish_draft(
    root: Path, catalog_path: Path, metadata: KnowledgeMetadata, source: bytes
) -> None:
    original = _read_bytes(_local_file(root, CATALOG_PATH), limit=MAX_CATALOG_BYTES)
    try:
        catalog = KnowledgeCatalog.model_validate_json(original)
        updated = KnowledgeCatalog(
            schema_version=catalog.schema_version,
            include_runbooks=catalog.include_runbooks,
            documents=(*catalog.documents, metadata),
        )
        _combined_catalog(root, updated)
    except ValidationError as exc:
        raise CorpusError(f"Cannot update knowledge catalog: {exc.errors()[0]['msg']}") from exc

    # Preserve the author-provided keys and values in existing entries.
    data = json.loads(original)
    data.setdefault("documents", []).append(metadata.model_dump(mode="json"))
    contents = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    if len(contents) > MAX_CATALOG_BYTES:
        raise CorpusError("Updated knowledge catalog exceeds its size limit")

    destination = root / metadata.file
    with TemporaryDirectory(prefix=".draft-", dir=catalog_path.parent) as directory:
        staged_source = Path(directory) / destination.name
        staged_catalog = Path(directory) / catalog_path.name
        staged_source.write_bytes(source)
        staged_catalog.write_bytes(contents)
        copymode(catalog_path, staged_catalog)
        try:
            os.link(staged_source, destination)
        except FileExistsError as exc:
            raise CorpusError(f"Draft destination already exists: {metadata.file}") from exc
        try:
            # Publish the source first so readers never see an entry for a partial file.
            os.replace(staged_catalog, catalog_path)
        except OSError:
            destination.unlink()
            raise


def load_knowledge_draft(root: Path, document_id: str) -> KnowledgeDocument:
    """Extract one catalogued draft without opening other documents."""
    root = root.resolve()
    for metadata in _load_metadata(root):
        if metadata.id != document_id:
            continue
        if metadata.status != "draft":
            raise CorpusError(f"Knowledge document is not a draft: {document_id}")
        source = _read_document_source(root, metadata)
        return _extract_document(LocalDocumentExtractor(), metadata, source)

    raise CorpusError(f"Unknown knowledge document: {document_id}")


def load_knowledge_corpus(
    root: Path,
    *,
    include_drafts: bool = False,
    extractor: DocumentExtractor | None = None,
) -> tuple[KnowledgeDocument, ...]:
    root = root.resolve()

    if not root.is_dir():
        raise CorpusError("Knowledge root does not exist")

    metadata = _load_metadata(root)
    active_extractor = extractor or LocalDocumentExtractor()

    documents: list[KnowledgeDocument] = []
    total_source_bytes = 0

    for item in metadata:
        if item.status != "approved" and not include_drafts:
            continue

        source = _read_document_source(root, item)
        total_source_bytes += len(source)

        if total_source_bytes > MAX_CORPUS_BYTES:
            raise CorpusError("Selected corpus exceeds its total size limit")

        documents.append(_extract_document(active_extractor, item, source))

    return tuple(documents)
