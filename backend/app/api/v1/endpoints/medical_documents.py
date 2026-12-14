"""HHMS Medical Document API endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status

from app.dependencies.auth import CurrentUserDependency
from app.dependencies.database import DatabaseSession
from app.dependencies.permissions import require
from app.schemas.medical_document import (
    MedicalDocumentCreate,
    MedicalDocumentRead,
    MedicalDocumentSearchHit,
    MedicalDocumentSearchResponse,
    MedicalDocumentUpdate,
)
from app.services.document_search import search_documents
from app.services.medical_document import medical_document_service

router = APIRouter(prefix="/medical-documents", tags=["Medical Records"])

@router.get("", response_model=list[MedicalDocumentRead], dependencies=[Depends(require("mrd.read"))])
async def list_medical_documents(
    db: DatabaseSession, _: CurrentUserDependency,
    patient_id: int = Query(gt=0), skip: int = Query(default=0, ge=0), limit: int = Query(default=100, ge=1, le=200),
) -> list[MedicalDocumentRead]:
    return await medical_document_service.list_by_patient(db, patient_id, skip, limit)

@router.post("", response_model=MedicalDocumentRead, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require("mrd.write"))])
async def create_medical_document(
    document_in: MedicalDocumentCreate, db: DatabaseSession, current_user: CurrentUserDependency,
) -> MedicalDocumentRead:
    return await medical_document_service.create(db, document_in, current_user.id)

# Declared before /{document_id}: FastAPI matches routes in order, and "search"
# would otherwise be handed to the int path parameter and rejected as a 422.
@router.get(
    "/search",
    response_model=MedicalDocumentSearchResponse,
    dependencies=[Depends(require("mrd.read"))],
)
async def search_medical_documents(
    db: DatabaseSession,
    _: CurrentUserDependency,
    q: str = Query(min_length=1, max_length=200, description="Words the document must contain"),
    patient_id: int | None = Query(default=None, gt=0),
    limit: int = Query(default=50, ge=1, le=200),
) -> MedicalDocumentSearchResponse:
    outcome = await search_documents(db, q, limit=limit, patient_id=patient_id)
    return MedicalDocumentSearchResponse(
        query=q,
        results=[
            MedicalDocumentSearchHit(
                id=hit.document.id,
                patient_id=hit.document.patient_id,
                document_number=hit.document.document_number,
                document_type=hit.document.document_type,
                document_title=hit.document.document_title,
                document_date=hit.document.document_date,
                snippet=hit.snippet,
                matched=hit.matched,
            )
            for hit in outcome.results
        ],
        dropped=outcome.dropped,
        without_text=outcome.without_text,
        scanned=outcome.scanned,
        reason=outcome.reason,
    )


@router.get("/{document_id}", response_model=MedicalDocumentRead, dependencies=[Depends(require("mrd.read"))])
async def get_medical_document(document_id: int, db: DatabaseSession, _: CurrentUserDependency) -> MedicalDocumentRead:
    return await medical_document_service.get_by_id(db, document_id)

@router.patch("/{document_id}", response_model=MedicalDocumentRead, dependencies=[Depends(require("mrd.write"))])
async def update_medical_document(
    document_id: int, document_in: MedicalDocumentUpdate, db: DatabaseSession, _: CurrentUserDependency,
) -> MedicalDocumentRead:
    return await medical_document_service.update(db, document_id, document_in)

__all__ = ["router"]
