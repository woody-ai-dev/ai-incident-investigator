import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal, Self
from uuid import UUID, uuid4

from pydantic import Field, ValidationError, model_validator

from ai_incident_investigator.knowledge.corpus import (
    add_knowledge_draft_bytes,
    load_knowledge_catalogs,
    load_knowledge_metadata,
    lock_knowledge_directory,
)
from ai_incident_investigator.knowledge.documents import (
    DocumentFormat,
    DocumentType,
    KnowledgeMetadata,
)
from ai_incident_investigator.knowledge.loader import CorpusError
from ai_incident_investigator.knowledge.models import Identifier, KnowledgeModel, NonEmptyText

MAX_FOLDERS = 100
MAX_LIBRARY_BYTES = 64 * 1024
FolderName = Annotated[str, Field(min_length=1, max_length=100)]


class LibraryConflict(ValueError):
    """The folder cannot be created in the current library."""


class LibraryItemNotFound(ValueError):
    """The requested document or folder is absent."""


class CreateFolder(KnowledgeModel):
    name: FolderName


class Folder(CreateFolder):
    id: UUID


class SetDocumentFolder(KnowledgeModel):
    folder_id: UUID | None


class DraftUpload(KnowledgeModel):
    id: Identifier
    title: NonEmptyText
    document_type: DocumentType
    service: Identifier
    environment: Identifier
    owner: NonEmptyText


class DocumentVersion(KnowledgeModel):
    id: Identifier
    format: DocumentFormat
    version: int
    status: Literal["draft", "approved"]


class LibraryDocument(DocumentVersion, SetDocumentFolder):
    title: str
    service: Identifier
    environment: Identifier
    can_upload_version: bool


class Library(KnowledgeModel):
    folders: tuple[Folder, ...]
    documents: tuple[LibraryDocument, ...]


class _Organization(KnowledgeModel):
    schema_version: Literal[1] = 1
    folders: tuple[Folder, ...] = Field(default=(), max_length=MAX_FOLDERS)
    assignments: dict[Identifier, UUID] = Field(default_factory=dict, max_length=100)

    @model_validator(mode="after")
    def validate_folders(self) -> Self:
        ids = {folder.id for folder in self.folders}
        names = {folder.name.casefold() for folder in self.folders}
        if len(ids) != len(self.folders) or len(names) != len(self.folders):
            raise ValueError("Folder IDs and names must be unique")
        if not ids.issuperset(self.assignments.values()):
            raise ValueError("Document assignments must reference existing folders")
        return self


def _read_organization(path: Path) -> _Organization:
    try:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise CorpusError("Knowledge folders must be stored in a regular file")
        with path.open("rb") as source:
            data = source.read(MAX_LIBRARY_BYTES + 1)
    except FileNotFoundError:
        return _Organization()
    except OSError as exc:
        raise CorpusError("Cannot read knowledge folders") from exc
    if len(data) > MAX_LIBRARY_BYTES:
        raise CorpusError("Knowledge folders file is too large")
    try:
        return _Organization.model_validate_json(data)
    except ValidationError as exc:
        raise CorpusError("Invalid knowledge folders file") from exc


def _write_organization(path: Path, organization: _Organization) -> None:
    with TemporaryDirectory(prefix=".folders-", dir=path.parent) as directory:
        staged = Path(directory) / path.name
        staged.write_text(organization.model_dump_json(indent=2) + "\n", encoding="utf-8")
        os.replace(staged, path)


def _document(
    metadata: KnowledgeMetadata, folder_id: UUID | None, *, can_upload_version: bool
) -> LibraryDocument:
    return LibraryDocument(
        id=metadata.id,
        title=metadata.title,
        format=metadata.source_format,
        version=metadata.version,
        service=metadata.service,
        environment=metadata.environment,
        status=metadata.status,
        folder_id=folder_id,
        can_upload_version=can_upload_version,
    )


def list_library(root: Path) -> Library:
    root = root.resolve()
    general, combined = load_knowledge_catalogs(root)
    general_ids = {document.id for document in general.documents}
    organization = _read_organization(root / "knowledge/folders.json")
    return Library(
        folders=tuple(sorted(organization.folders, key=lambda folder: folder.name.casefold())),
        documents=tuple(
            _document(
                item,
                organization.assignments.get(item.id),
                can_upload_version=item.id in general_ids,
            )
            for item in sorted(combined.documents, key=lambda item: item.id)
        ),
    )


def upload_draft(
    root: Path, fields: DraftUpload, source_format: DocumentFormat, source: bytes
) -> LibraryDocument:
    preview = add_knowledge_draft_bytes(
        root,
        source,
        source_suffix=f".{source_format.value}",
        document_id=fields.id,
        title=fields.title,
        document_type=fields.document_type,
        service=fields.service,
        environment=fields.environment,
        owner=fields.owner,
    )
    return _document(preview.metadata, None, can_upload_version=True)


def create_folder(root: Path, request: CreateFolder) -> Folder:
    root = root.resolve()
    path = root / "knowledge/folders.json"
    with lock_knowledge_directory(path.parent):
        load_knowledge_metadata(root)
        organization = _read_organization(path)
        if any(
            folder.name.casefold() == request.name.casefold() for folder in organization.folders
        ):
            raise LibraryConflict("A folder with that name already exists.")
        if len(organization.folders) == MAX_FOLDERS:
            raise LibraryConflict("The library has reached its folder limit.")
        folder = Folder(id=uuid4(), name=request.name)
        _write_organization(
            path,
            _Organization(
                folders=(*organization.folders, folder), assignments=organization.assignments
            ),
        )
    return folder


def delete_folder(root: Path, folder_id: UUID) -> None:
    root = root.resolve()
    path = root / "knowledge/folders.json"
    with lock_knowledge_directory(path.parent):
        load_knowledge_metadata(root)
        organization = _read_organization(path)
        folders = tuple(folder for folder in organization.folders if folder.id != folder_id)
        if len(folders) == len(organization.folders):
            return
        assignments = {
            document_id: assigned_folder
            for document_id, assigned_folder in organization.assignments.items()
            if assigned_folder != folder_id
        }
        _write_organization(path, _Organization(folders=folders, assignments=assignments))


def set_document_folder(root: Path, document_id: str, folder_id: UUID | None) -> LibraryDocument:
    root = root.resolve()
    path = root / "knowledge/folders.json"
    with lock_knowledge_directory(path.parent):
        general, combined = load_knowledge_catalogs(root)
        documents = {item.id: item for item in combined.documents}
        if document_id not in documents:
            raise LibraryItemNotFound("Document not found.")
        organization = _read_organization(path)
        if folder_id is not None and all(folder.id != folder_id for folder in organization.folders):
            raise LibraryItemNotFound("Folder not found.")
        if organization.assignments.get(document_id) != folder_id:
            assignments = {
                key: value
                for key, value in organization.assignments.items()
                if key in documents and key != document_id
            }
            if folder_id is not None:
                assignments[document_id] = folder_id
            _write_organization(
                path, _Organization(folders=organization.folders, assignments=assignments)
            )
    return _document(
        documents[document_id],
        folder_id,
        can_upload_version=any(item.id == document_id for item in general.documents),
    )
