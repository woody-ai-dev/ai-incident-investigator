import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path, PurePosixPath
from shutil import copymode
from tempfile import TemporaryDirectory
from uuid import uuid4

from pydantic import ValidationError

from ai_incident_investigator.knowledge.documents import (
    MAX_SOURCE_BYTES,
    ExtractionError,
    KnowledgeCatalog,
    KnowledgeDocument,
    KnowledgeMetadata,
    SourceReview,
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


class DraftConflict(CorpusError):
    """A draft's ID or destination already exists."""


class DraftReviewConflict(CorpusError):
    """The reviewed draft has changed or already been approved."""


class DocumentVersionConflict(CorpusError):
    """The current version changed before the replacement was published."""


class KnowledgeDocumentNotFound(CorpusError):
    """The requested document is absent from the combined catalog."""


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


def _parse_catalogs(root: Path, original: bytes) -> tuple[KnowledgeCatalog, KnowledgeCatalog]:
    try:
        catalog = KnowledgeCatalog.model_validate_json(original)
        return catalog, _combined_catalog(root, catalog)
    except ValidationError as exc:
        raise CorpusError(f"Invalid knowledge catalog: {exc.errors()[0]['msg']}") from exc


def load_knowledge_catalogs(root: Path) -> tuple[KnowledgeCatalog, KnowledgeCatalog]:
    """Read the general and combined catalogs from the same catalog snapshot."""
    root = root.resolve()
    original = _read_bytes(_local_file(root, CATALOG_PATH), limit=MAX_CATALOG_BYTES)
    return _parse_catalogs(root, original)


def load_knowledge_metadata(root: Path) -> tuple[KnowledgeMetadata, ...]:
    """Read the combined catalogs without opening or extracting document sources."""
    _, catalog = load_knowledge_catalogs(root)
    return tuple(sorted(catalog.documents, key=lambda document: document.id))


def _extract_document(
    extractor: DocumentExtractor,
    metadata: KnowledgeMetadata,
    source: bytes,
) -> KnowledgeDocument:
    source_sha256 = sha256(source).hexdigest()
    if metadata.source_review is not None and source_sha256 != metadata.source_review.source_sha256:
        raise CorpusError(f"Approved source has changed and requires a new review: {metadata.id}")

    try:
        document = extractor.extract(metadata, source)
    except (ExtractionError, ValidationError) as exc:
        raise CorpusError(f"Cannot prepare document: {metadata.id}") from exc

    if document.metadata != metadata:
        raise CorpusError(f"Extractor changed document metadata: {metadata.id}")

    if document.source_sha256 != source_sha256:
        raise CorpusError(f"Extractor returned an invalid source hash: {metadata.id}")

    return document


def _read_document_source(root: Path, metadata: KnowledgeMetadata) -> bytes:
    return _read_bytes(_local_file(root, metadata.file), limit=MAX_SOURCE_BYTES)


@contextmanager
def lock_knowledge_directory(directory: Path) -> Iterator[None]:
    try:
        import fcntl
    except ImportError as exc:
        raise CorpusError(
            "Updating the knowledge library requires a POSIX filesystem lock"
        ) from exc

    # Lock the directory so replacing catalog.json does not replace the lock.
    try:
        directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(directory_fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(directory_fd)
    except OSError as exc:
        raise CorpusError(f"Cannot update knowledge catalog: {exc}") from exc


def _stage_catalog(catalog_path: Path, staged_catalog: Path, data: object) -> None:
    contents = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(contents) > MAX_CATALOG_BYTES:
        raise CorpusError("Updated knowledge catalog exceeds its size limit")
    staged_catalog.write_bytes(contents)
    copymode(catalog_path, staged_catalog)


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
    if not source_path.is_file():
        raise CorpusError(f"Draft source must be a regular file: {source_path}")
    return add_knowledge_draft_bytes(
        root,
        _read_bytes(source_path, limit=MAX_SOURCE_BYTES),
        source_suffix=source_path.suffix.lower(),
        document_id=document_id,
        title=title,
        document_type=document_type,
        service=service,
        environment=environment,
        owner=owner,
    )


def add_knowledge_draft_bytes(
    root: Path,
    source: bytes,
    *,
    source_suffix: str,
    document_id: str,
    title: str,
    document_type: str,
    service: str,
    environment: str,
    owner: str,
) -> KnowledgeDocument:
    if not 0 < len(source) <= MAX_SOURCE_BYTES:
        raise CorpusError("Draft source is empty or too large")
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
            "file": f"knowledge/{document_id}{source_suffix}",
        }
    )
    root = root.resolve()
    catalog_path = _local_file(root, CATALOG_PATH)
    document = _extract_document(LocalDocumentExtractor(), metadata, source)

    with lock_knowledge_directory(catalog_path.parent):
        _publish_draft(root, catalog_path, metadata, source)
    return document


def _publish_draft(
    root: Path, catalog_path: Path, metadata: KnowledgeMetadata, source: bytes
) -> None:
    original = _read_bytes(_local_file(root, CATALOG_PATH), limit=MAX_CATALOG_BYTES)
    try:
        catalog = KnowledgeCatalog.model_validate_json(original)
        combined = _combined_catalog(root, catalog)
        if any(item.id == metadata.id for item in combined.documents):
            raise DraftConflict("Knowledge document IDs must be unique")
        KnowledgeCatalog(
            schema_version=catalog.schema_version,
            include_runbooks=False,
            documents=(*combined.documents, metadata),
        )
    except ValidationError as exc:
        raise CorpusError(f"Cannot update knowledge catalog: {exc.errors()[0]['msg']}") from exc

    # Preserve the author-provided keys and values in existing entries.
    data = json.loads(original)
    data.setdefault("documents", []).append(metadata.model_dump(mode="json"))
    _publish_source_and_catalog(catalog_path, data, root / metadata.file, source)


def _publish_source_and_catalog(
    catalog_path: Path, data: object, destination: Path, source: bytes
) -> None:
    with TemporaryDirectory(prefix=".draft-", dir=catalog_path.parent) as directory:
        staged_source = Path(directory) / destination.name
        staged_catalog = Path(directory) / catalog_path.name
        staged_source.write_bytes(source)
        _stage_catalog(catalog_path, staged_catalog, data)
        try:
            os.link(staged_source, destination)
        except FileExistsError as exc:
            raise DraftConflict(f"Draft destination already exists: {destination.name}") from exc
        try:
            # Publish the source first so readers never see an entry for a partial file.
            os.replace(staged_catalog, catalog_path)
        except OSError:
            destination.unlink()
            raise


def upload_knowledge_version(
    root: Path,
    document_id: str,
    source: bytes,
    *,
    source_suffix: str,
    expected_version: int,
    expected_status: str,
) -> KnowledgeMetadata:
    """Publish a new draft for one general-catalog document and keep its previous source."""
    if not 0 < len(source) <= MAX_SOURCE_BYTES:
        raise CorpusError("Draft source is empty or too large")
    root = root.resolve()
    catalog_path = _local_file(root, CATALOG_PATH)
    catalog, _ = load_knowledge_catalogs(root)
    current = _require_document(catalog.documents, document_id)
    if current.version != expected_version or current.status != expected_status:
        raise DocumentVersionConflict("The document changed; refresh the library and try again")

    # Give each source its own path so readers using the old catalog still see complete bytes.
    changes = {
        "file": f"knowledge/{current.id}-revision-{uuid4().hex}{source_suffix}",
        "version": current.version + 1,
        "status": "draft",
        "reviewed_by": None,
    }
    updated = KnowledgeMetadata.model_validate(
        {**current.model_dump(exclude={"source_review"}), **changes}
    )
    _extract_document(LocalDocumentExtractor(), updated, source)

    with lock_knowledge_directory(catalog_path.parent):
        original = _read_bytes(_local_file(root, CATALOG_PATH), limit=MAX_CATALOG_BYTES)
        catalog, combined = _parse_catalogs(root, original)
        if _require_document(catalog.documents, document_id) != current:
            raise DocumentVersionConflict("The document changed; refresh the library and try again")
        if any(item.file == updated.file for item in combined.documents):
            raise DraftConflict(f"Draft destination already exists: {updated.file}")

        data = json.loads(original)
        entry = data["documents"][catalog.documents.index(current)]
        entry.update(changes)
        entry.pop("source_review", None)
        _publish_source_and_catalog(catalog_path, data, root / updated.file, source)
    return updated


def _require_document(
    documents: tuple[KnowledgeMetadata, ...], document_id: str
) -> KnowledgeMetadata:
    metadata = next((item for item in documents if item.id == document_id), None)
    if metadata is None:
        raise KnowledgeDocumentNotFound(f"Unknown knowledge document: {document_id}")
    return metadata


def _require_draft(documents: tuple[KnowledgeMetadata, ...], document_id: str) -> KnowledgeMetadata:
    metadata = _require_document(documents, document_id)
    if metadata.status != "draft":
        raise DraftReviewConflict(f"Knowledge document is not a draft: {document_id}")
    return metadata


def load_knowledge_document_for_preview(
    root: Path, document_id: str
) -> tuple[KnowledgeDocument, bool]:
    """Extract one document and indicate whether its draft can be approved here."""
    root = root.resolve()
    general, combined = load_knowledge_catalogs(root)
    metadata = _require_document(combined.documents, document_id)
    document = _extract_document(
        LocalDocumentExtractor(), metadata, _read_document_source(root, metadata)
    )
    return document, metadata.status == "draft" and metadata in general.documents


def load_knowledge_draft(root: Path, document_id: str) -> KnowledgeDocument:
    """Extract one catalogued draft without opening other documents."""
    root = root.resolve()
    metadata = _require_draft(load_knowledge_metadata(root), document_id)
    return _extract_document(
        LocalDocumentExtractor(), metadata, _read_document_source(root, metadata)
    )


def approve_knowledge_draft(
    root: Path,
    document_id: str,
    *,
    expected_fingerprint: str,
    reviewed_by: str,
) -> KnowledgeMetadata:
    """Approve the previewed draft version in the general knowledge catalog."""
    root = root.resolve()
    catalog_path = _local_file(root, CATALOG_PATH)
    with lock_knowledge_directory(catalog_path.parent):
        original = _read_bytes(_local_file(root, CATALOG_PATH), limit=MAX_CATALOG_BYTES)
        try:
            catalog = KnowledgeCatalog.model_validate_json(original)
            _combined_catalog(root, catalog)
        except ValidationError as exc:
            raise CorpusError(f"Invalid knowledge catalog: {exc.errors()[0]['msg']}") from exc

        draft = _require_draft(catalog.documents, document_id)
        source_sha256 = sha256(_read_document_source(root, draft)).hexdigest()
        if draft.review_fingerprint(source_sha256) != expected_fingerprint:
            raise DraftReviewConflict(
                f"Draft preview no longer matches {document_id}; prepare it again"
            )

        approved = KnowledgeMetadata.model_validate(
            {**draft.model_dump(), "status": "approved", "reviewed_by": reviewed_by}
        )
        source_review = SourceReview(
            source_sha256=source_sha256, fingerprint=approved.review_fingerprint(source_sha256)
        )
        approved = KnowledgeMetadata.model_validate(
            {**approved.model_dump(), "source_review": source_review}
        )
        data = json.loads(original)
        data["documents"][catalog.documents.index(draft)].update(
            status=approved.status,
            reviewed_by=approved.reviewed_by,
            source_review=source_review.model_dump(mode="json"),
        )

        with TemporaryDirectory(prefix=".review-", dir=catalog_path.parent) as directory:
            staged_catalog = Path(directory) / catalog_path.name
            _stage_catalog(catalog_path, staged_catalog, data)
            os.replace(staged_catalog, catalog_path)
    return approved


def load_knowledge_corpus(
    root: Path,
    *,
    include_drafts: bool = False,
    extractor: DocumentExtractor | None = None,
) -> tuple[KnowledgeDocument, ...]:
    root = root.resolve()

    if not root.is_dir():
        raise CorpusError("Knowledge root does not exist")

    metadata = load_knowledge_metadata(root)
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
