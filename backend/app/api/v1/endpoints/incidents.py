"""The incident register - NABH PSQ.1.

`docs/NABH-MAPPING.md` listed PSQ.1 as `absent` with the words "Not implemented",
and this module is the answer to that row rather than a new claim: record, review,
close, and a report that says what is late.

Kept apart from `/compliance/adverse-events` on purpose. An adverse drug event is a
duty to the NCH under regulation 37 and has its own reporting clock; an incident is
what the hospital does about a fall, a wrong-patient sample or a near-miss. One
register cannot evidence both, and merging them would make the pharmacovigilance
count wrong in the direction that looks better.

Project : Hospital Homoeopathic Management System (HHMS)
Author  : Dr. Sohil Momin
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status

from app.dependencies.auth import CurrentUserDependency
from app.dependencies.database import DatabaseSession
from app.dependencies.permissions import require
from app.schemas.incident import (
    IncidentClose,
    IncidentCreate,
    IncidentRead,
    IncidentReview,
)
from app.services import incidents

router = APIRouter(prefix="/incidents", tags=["Incidents"])


def _user_id(user: CurrentUserDependency) -> int:
    return int(user["sub"])


@router.get(
    "/register",
    dependencies=[Depends(require("incidents.read"))],
)
async def incident_register(db: DatabaseSession, _: CurrentUserDependency) -> dict:
    """What the register holds, by status, severity and type, and what is overdue.

    Declared before ``/{incident_id}`` so that ``/register`` is a route and not a
    failed integer parse.
    """

    return await incidents.register_report(db)


@router.get(
    "",
    response_model=list[IncidentRead],
    dependencies=[Depends(require("incidents.read"))],
)
async def list_incidents(
    db: DatabaseSession,
    _: CurrentUserDependency,
    status_filter: str | None = Query(default=None, alias="status"),
    severity: str | None = None,
    incident_type: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[IncidentRead]:
    """The register, newest event first, optionally filtered."""

    return await incidents.list_incidents(
        db,
        status=status_filter,
        severity=severity,
        incident_type=incident_type,
        limit=limit,
    )


@router.post(
    "",
    response_model=IncidentRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require("incidents.write"))],
)
async def record_incident(
    data: IncidentCreate,
    db: DatabaseSession,
    current_user: CurrentUserDependency,
) -> IncidentRead:
    """Write an incident down, including a near-miss."""

    return await incidents.record(
        db,
        incident_type=data.incident_type,
        severity=data.severity,
        occurred_at=data.occurred_at,
        description=data.description,
        recorded_by=_user_id(current_user),
        patient_id=data.patient_id,
        location=data.location,
        immediate_action=data.immediate_action,
    )


@router.get(
    "/{incident_id}",
    response_model=IncidentRead,
    dependencies=[Depends(require("incidents.read"))],
)
async def get_incident(
    incident_id: int, db: DatabaseSession, _: CurrentUserDependency
) -> IncidentRead:
    return await incidents.get(db, incident_id)


@router.post(
    "/{incident_id}/review",
    response_model=IncidentRead,
    dependencies=[Depends(require("incidents.review"))],
)
async def review_incident(
    incident_id: int,
    data: IncidentReview,
    db: DatabaseSession,
    current_user: CurrentUserDependency,
) -> IncidentRead:
    """Record what was learned. Separated from ``incidents.write`` because the
    person who saw the incident is not always the person who reviews it."""

    return await incidents.review(
        db,
        incident_id=incident_id,
        review_notes=data.review_notes,
        reviewed_by=_user_id(current_user),
    )


@router.post(
    "/{incident_id}/close",
    response_model=IncidentRead,
    dependencies=[Depends(require("incidents.review"))],
)
async def close_incident(
    incident_id: int,
    data: IncidentClose,
    db: DatabaseSession,
    current_user: CurrentUserDependency,
) -> IncidentRead:
    """Close a reviewed incident, saying what changed."""

    return await incidents.close(
        db,
        incident_id=incident_id,
        closure_notes=data.closure_notes,
        closed_by=_user_id(current_user),
    )


__all__ = ["router"]
