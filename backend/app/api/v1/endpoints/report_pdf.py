"""PDF rendering + report scheduling endpoints (Batch 115/116).

* ``POST /reports/pdf`` — render any print-envelope payload to a PDF.
* ``/reports/schedules`` — CRUD, manual fire, and artifact download for
  recurring scheduled reports (admin-gated, mirroring the maintenance
  surface).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse, Response

from app.dependencies.auth import CurrentUserDependency
from app.dependencies.database import DatabaseSession
from app.dependencies.permissions import require
from app.schemas.report_pdf import (
    PdfRenderRequest,
    ReportScheduleCreate,
    ReportScheduleRead,
    ReportScheduleRunRead,
    ReportScheduleUpdate,
)
from app.services.administration import _require_admin
from app.services.report_pdf import ENVELOPE_KINDS, render_envelope_pdf
from app.services.report_scheduler import report_scheduler_service, scheduled_reports_dir

router = APIRouter(prefix="/reports", tags=["Reports"])


def pdf_response(pdf_bytes: bytes, filename: str) -> Response:
    """One A4 PDF, rendered in memory, as the attachment the caller asked for."""

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def actor_id(user: CurrentUserDependency) -> int:
    return int(str(user["sub"]))


@router.get("/pdf/types", dependencies=[Depends(require("reporting.export"))])
async def pdf_envelope_types(_: CurrentUserDependency) -> dict:
    """Envelope report types the server can render to PDF."""
    return {"report_types": sorted(ENVELOPE_KINDS)}


@router.post("/pdf", dependencies=[Depends(require("reporting.export"))])
async def render_pdf(
    payload: PdfRenderRequest, _: CurrentUserDependency
) -> Response:
    """Render a prepared print envelope into an A4 portrait PDF document."""
    try:
        pdf_bytes = render_envelope_pdf(payload.envelope)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    # B131: this was a FileResponse(None, content=...) — and FileResponse has no
    # `content` parameter, so every call to this route raised TypeError instead of
    # returning a PDF. The bytes are in memory, so they belong in a Response.
    return pdf_response(pdf_bytes, "hhms-report.pdf")


# ---------------------------------------------------------------------------
# Scheduled reports (admin-gated)
# ---------------------------------------------------------------------------

schedule_router = APIRouter(prefix="/maintenance/report-schedules", tags=["Maintenance"])


@schedule_router.get(
    "", response_model=list[ReportScheduleRead],
    dependencies=[Depends(require('reporting.export'))],
)
async def list_schedules(db: DatabaseSession, user: CurrentUserDependency):
    await _require_admin(db, actor_id(user))
    return await report_scheduler_service.list_jobs(db)


@schedule_router.post(
    "", response_model=ReportScheduleRead, status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require('reporting.export'))],
)
async def create_schedule(data: ReportScheduleCreate, db: DatabaseSession, user: CurrentUserDependency):
    await _require_admin(db, actor_id(user))
    try:
        return await report_scheduler_service.create_job(
            db,
            name=data.name,
            envelope_type=data.envelope_type,
            request_params=data.request_params,
            cadence=data.cadence,
            enabled=data.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@schedule_router.patch(
    "/{job_id}", response_model=ReportScheduleRead,
    dependencies=[Depends(require('reporting.export'))],
)
async def update_schedule(job_id: int, data: ReportScheduleUpdate, db: DatabaseSession, user: CurrentUserDependency):
    await _require_admin(db, actor_id(user))
    try:
        return await report_scheduler_service.update_job(db, job_id, data.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


# NOTE: do NOT pass response_class=None here — FastAPI falls back to the
# router/app default response class for OpenAPI generation; an explicit None
# makes app.openapi() raise "A response class is needed to generate OpenAPI",
# which breaks /openapi.json and the Swagger UI ("Failed to load API definition").
@schedule_router.delete(
    "/{job_id}", status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require('reporting.export'))],
)
async def delete_schedule(job_id: int, db: DatabaseSession, user: CurrentUserDependency):
    await _require_admin(db, actor_id(user))
    await report_scheduler_service.delete_job(db, job_id)
    return None


@schedule_router.post(
    "/{job_id}/run", response_model=ReportScheduleRunRead,
    dependencies=[Depends(require('reporting.export'))],
)
async def run_schedule_now(job_id: int, db: DatabaseSession, user: CurrentUserDependency):
    await _require_admin(db, actor_id(user))
    return await report_scheduler_service.fire_job(db, job_id)


@schedule_router.get(
    "/{job_id}/runs", response_model=list[ReportScheduleRunRead],
    dependencies=[Depends(require('reporting.export'))],
)
async def schedule_runs(job_id: int, db: DatabaseSession, user: CurrentUserDependency):
    await _require_admin(db, actor_id(user))
    await report_scheduler_service._get_row(db, job_id)  # 404 if unknown
    return await report_scheduler_service.job_runs(db, job_id)


@schedule_router.get(
    "/{job_id}/artifacts/{name}",
    dependencies=[Depends(require('reporting.export'))],
)
async def download_artifact(job_id: int, name: str, db: DatabaseSession, user: CurrentUserDependency) -> FileResponse:
    await _require_admin(db, actor_id(user))
    await report_scheduler_service._get_row(db, job_id)  # 404 if unknown
    root = scheduled_reports_dir().resolve()
    target = (root / name).resolve()
    if not target.is_file() or root not in target.parents:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Artifact not found")
    return FileResponse(target, media_type="application/pdf", filename=name)


__all__ = ["pdf_response", "router", "schedule_router"]
