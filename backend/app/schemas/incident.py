"""HHMS incident register schemas (NABH PSQ.1)."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from app.schemas.base import BaseSchema


class IncidentCreate(BaseSchema):
    incident_type: str = Field(
        description="fall, pressure_ulcer, wrong_patient, sentinel, medication_error or other"
    )
    severity: str = Field(
        description="near_miss, minor, moderate, major or sentinel"
    )
    occurred_at: datetime
    description: str
    patient_id: int | None = None
    location: str | None = None
    immediate_action: str | None = None

    #: Not accepted from the client: the server takes the recorder from the token.
    #: A field the caller can set is a field the caller can forge.


class IncidentReview(BaseSchema):
    review_notes: str


class IncidentClose(BaseSchema):
    closure_notes: str


class IncidentRead(BaseSchema):
    id: int
    patient_id: int | None
    incident_type: str
    severity: str
    occurred_at: datetime
    location: str | None
    description: str
    immediate_action: str | None
    status: str
    recorded_by: int
    reviewed_by: int | None
    reviewed_at: datetime | None
    review_notes: str | None
    closed_by: int | None
    closed_at: datetime | None
    closure_notes: str | None
    created_at: datetime
    updated_at: datetime


__all__ = ["IncidentClose", "IncidentCreate", "IncidentRead", "IncidentReview"]
