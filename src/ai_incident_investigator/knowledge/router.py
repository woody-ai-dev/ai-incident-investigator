from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from ai_incident_investigator.knowledge.library import (
    CreateFolder,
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
)
from ai_incident_investigator.knowledge.loader import CorpusError
from ai_incident_investigator.knowledge.models import Identifier
from ai_incident_investigator.settings import Settings, get_settings

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


def get_library_root(settings: Annotated[Settings, Depends(get_settings)]) -> Path:
    if settings.knowledge_root is None:
        raise HTTPException(status_code=503, detail="Knowledge library is not configured.")
    return settings.knowledge_root


LibraryRoot = Annotated[Path, Depends(get_library_root)]


@router.get("/library")
def read_library(root: LibraryRoot) -> Library:
    try:
        return list_library(root)
    except CorpusError:
        raise HTTPException(status_code=503, detail="Knowledge library is unavailable.") from None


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
