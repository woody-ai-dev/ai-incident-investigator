from collections.abc import Callable
from pathlib import Path, PurePath
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.routing import APIRoute
from pydantic import Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.middleware.body_limit import RequestBodyLimitMiddleware

from ai_incident_investigator.knowledge.corpus import (
    DocumentVersionConflict,
    DraftConflict,
    DraftReviewConflict,
    KnowledgeDocumentNotFound,
    approve_knowledge_draft,
    upload_knowledge_version,
)
from ai_incident_investigator.knowledge.documents import (
    MAX_SOURCE_BYTES,
    DocumentFormat,
    ExtractionError,
    Sha256,
)
from ai_incident_investigator.knowledge.index_status import (
    IndexStatusUnavailable,
    SnapshotStatus,
    connect_for_library_index_status,
    read_index_status,
)
from ai_incident_investigator.knowledge.library import (
    CreateFolder,
    DocumentVersion,
    DraftUpload,
    Folder,
    Library,
    LibraryConflict,
    LibraryDocument,
    LibraryItemNotFound,
    SetDocumentFolder,
    create_folder,
    delete_folder,
    list_library,
    set_document_folder,
    upload_draft,
)
from ai_incident_investigator.knowledge.loader import CorpusError
from ai_incident_investigator.knowledge.models import Identifier, KnowledgeModel, NonEmptyText
from ai_incident_investigator.knowledge.preview import DocumentPreview, preview_document
from ai_incident_investigator.knowledge.retrieval_chunks import ChunkingError
from ai_incident_investigator.knowledge.vector_index import KnowledgeIndexError
from ai_incident_investigator.settings import Settings, get_settings

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


def get_library_root(settings: Annotated[Settings, Depends(get_settings)]) -> Path:
    if settings.knowledge_root is None:
        raise HTTPException(status_code=503, detail="Knowledge library is not configured.")
    return settings.knowledge_root


LibraryRoot = Annotated[Path, Depends(get_library_root)]
REVIEW_CHANGED = "The draft changed or was already approved. Reload the preview."


class ApproveDraft(KnowledgeModel):
    review_fingerprint: Sha256
    reviewed_by: NonEmptyText


class DraftApproval(KnowledgeModel):
    id: Identifier
    title: NonEmptyText
    status: Literal["approved"] = "approved"
    reviewed_by: NonEmptyText


class VersionUpload(KnowledgeModel):
    expected_version: Annotated[int, Field(strict=True, ge=1)]
    expected_status: Literal["draft", "approved"]


class DraftUploadRoute(APIRoute):
    def __init__(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
        super().__init__(path, endpoint, **kwargs)
        self.app = RequestBodyLimitMiddleware(self.app, max_body_size=MAX_SOURCE_BYTES + 16 * 1024)


async def _read_draft_upload[Fields: KnowledgeModel](
    request: Request, metadata_model: type[Fields]
) -> tuple[Fields, DocumentFormat, bytes]:
    # Require a non-safelisted header so cross-origin HTML forms cannot submit uploads.
    if request.headers.get("X-Requested-With") != "XMLHttpRequest":
        raise HTTPException(status_code=403, detail="Upload requires X-Requested-With.")
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if content_type != "multipart/form-data":
        raise HTTPException(status_code=415, detail="Upload must use multipart form data.")

    async with request.form(max_files=1, max_fields=1, max_part_size=8 * 1024) as form:
        file = form.get("file")
        metadata = form.get("metadata")
        if not isinstance(file, UploadFile) or not isinstance(metadata, str):
            raise HTTPException(status_code=422, detail="A file and its metadata are required.")
        try:
            fields = metadata_model.model_validate_json(metadata)
        except ValidationError:
            raise HTTPException(status_code=422, detail="Invalid draft metadata.") from None
        try:
            source_format = DocumentFormat(PurePath(file.filename or "").suffix.lower()[1:])
        except ValueError:
            raise HTTPException(
                status_code=415, detail="Choose a Markdown, HTML, or PDF file."
            ) from None
        source = await file.read(MAX_SOURCE_BYTES + 1)

    if len(source) > MAX_SOURCE_BYTES:
        raise HTTPException(status_code=413, detail="The file exceeds the 10 MiB limit.")
    if not source:
        raise HTTPException(status_code=422, detail="The file is empty.")
    return fields, source_format, source


def _draft_upload_error(exc: CorpusError) -> HTTPException:
    if isinstance(exc.__cause__, ExtractionError):
        return HTTPException(status_code=422, detail=str(exc.__cause__))
    if isinstance(exc.__cause__, ValidationError):
        return HTTPException(status_code=422, detail="Invalid draft content.")
    return HTTPException(status_code=503, detail="Could not save the knowledge draft.")


async def add_draft(request: Request, root: LibraryRoot) -> LibraryDocument:
    fields, source_format, source = await _read_draft_upload(request, DraftUpload)
    try:
        return await run_in_threadpool(upload_draft, root, fields, source_format, source)
    except DraftConflict:
        raise HTTPException(
            status_code=409, detail="A document with this ID or path already exists."
        ) from None
    except ValidationError:
        raise HTTPException(status_code=422, detail="Invalid draft metadata.") from None
    except CorpusError as exc:
        raise _draft_upload_error(exc) from None


router.add_api_route(
    "/drafts", add_draft, methods=["POST"], status_code=201, route_class_override=DraftUploadRoute
)


async def add_document_version(
    request: Request, document_id: Identifier, root: LibraryRoot
) -> DocumentVersion:
    fields, source_format, source = await _read_draft_upload(request, VersionUpload)
    try:
        updated = await run_in_threadpool(
            upload_knowledge_version,
            root,
            document_id,
            source,
            source_suffix=f".{source_format.value}",
            expected_version=fields.expected_version,
            expected_status=fields.expected_status,
        )
    except KnowledgeDocumentNotFound:
        raise HTTPException(
            status_code=404, detail="Document not found in the editable knowledge catalog."
        ) from None
    except DocumentVersionConflict:
        raise HTTPException(
            status_code=409, detail="The document changed. Refresh the library and try again."
        ) from None
    except DraftConflict:
        raise HTTPException(status_code=409, detail="Draft destination already exists.") from None
    except CorpusError as exc:
        raise _draft_upload_error(exc) from None
    return DocumentVersion(
        id=updated.id, format=updated.source_format, version=updated.version, status=updated.status
    )


router.add_api_route(
    "/documents/{document_id}/versions",
    add_document_version,
    methods=["POST"],
    status_code=201,
    route_class_override=DraftUploadRoute,
)


@router.get("/library")
def read_library(root: LibraryRoot) -> Library:
    try:
        return list_library(root)
    except CorpusError:
        raise HTTPException(status_code=503, detail="Knowledge library is unavailable.") from None


@router.get("/index-status")
def read_library_index_status(root: LibraryRoot, response: Response) -> SnapshotStatus:
    try:
        snapshot = read_index_status(root, connect_for_library_index_status)
    except IndexStatusUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except (CorpusError, ChunkingError, KnowledgeIndexError):
        raise HTTPException(
            status_code=503, detail="Could not prepare the approved documents for the index check."
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return snapshot


@router.get("/documents/{document_id}/preview")
def read_document_preview(
    document_id: Identifier,
    root: LibraryRoot,
    response: Response,
    page: Annotated[int, Query(ge=1)] = 1,
    review_fingerprint: Sha256 | None = None,
) -> DocumentPreview:
    try:
        preview = preview_document(
            root, document_id, page=page, expected_fingerprint=review_fingerprint
        )
    except KnowledgeDocumentNotFound:
        raise HTTPException(status_code=404, detail="Document not found.") from None
    except DraftReviewConflict:
        raise HTTPException(status_code=409, detail=REVIEW_CHANGED) from None
    except ChunkingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except CorpusError as exc:
        if isinstance(exc.__cause__, ExtractionError):
            raise HTTPException(status_code=422, detail=str(exc.__cause__)) from None
        raise HTTPException(
            status_code=503, detail="The document source could not be prepared."
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return preview


@router.post("/documents/{document_id}/approval")
def approve_draft(
    request: Request, document_id: Identifier, review: ApproveDraft, root: LibraryRoot
) -> DraftApproval:
    # Apply the same cross-origin request guard as draft upload.
    if request.headers.get("X-Requested-With") != "XMLHttpRequest":
        raise HTTPException(status_code=403, detail="Approval requires X-Requested-With.")
    try:
        approved = approve_knowledge_draft(
            root,
            document_id,
            expected_fingerprint=review.review_fingerprint,
            reviewed_by=review.reviewed_by,
        )
    except KnowledgeDocumentNotFound:
        raise HTTPException(
            status_code=404, detail="Draft not found in the knowledge catalog."
        ) from None
    except DraftReviewConflict:
        raise HTTPException(status_code=409, detail=REVIEW_CHANGED) from None
    except CorpusError:
        raise HTTPException(status_code=503, detail="Could not approve the draft.") from None
    return DraftApproval(id=approved.id, title=approved.title, reviewed_by=review.reviewed_by)


@router.post("/folders", status_code=201)
def add_folder(request: CreateFolder, root: LibraryRoot) -> Folder:
    try:
        return create_folder(root, request)
    except LibraryConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except CorpusError:
        raise HTTPException(status_code=503, detail="Could not save knowledge folders.") from None


@router.delete("/folders/{folder_id}", status_code=204)
def remove_folder(folder_id: UUID, root: LibraryRoot) -> Response:
    try:
        delete_folder(root, folder_id)
    except CorpusError:
        raise HTTPException(
            status_code=503, detail="Could not delete the knowledge folder."
        ) from None
    return Response(status_code=204)


@router.put("/documents/{document_id}/folder")
def move_document(
    document_id: Identifier, request: SetDocumentFolder, root: LibraryRoot
) -> LibraryDocument:
    try:
        return set_document_folder(root, document_id, request.folder_id)
    except LibraryItemNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except CorpusError:
        raise HTTPException(status_code=503, detail="Could not save knowledge folders.") from None
