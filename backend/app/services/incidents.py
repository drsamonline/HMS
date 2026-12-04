"""
Recording, reviewing and closing patient-safety incidents.

Three acts, deliberately separate, because PSQ.1 asks for all three and a hospital
that only does the first has a list, not a register:

* ``record`` - anyone who saw it writes it down, including a near-miss;
* ``review`` - a named person looks at it and says what was learned;
* ``close`` - the incident is finished, with a closure note that says what changed.

The order is enforced rather than assumed: an incident cannot be closed without
being reviewed, and cannot be reviewed twice. The audit trail keeps each act, so
"who closed this, and on what grounds" is answerable from the record.

Project : Hospital Homoeopathic Management System (HHMS)
Author  : Dr. Sohil Momin
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleException, ResourceNotFoundException
from app.models.incident import INCIDENT_TYPES, SEVERITIES, STATUSES, Incident
from app.models.patient import Patient
from app.services import audit

#: How long an incident may sit open before the register calls it overdue. Seven
#: days is the hospital's own review cycle, not a NABH figure - NABH asks that a
#: review happens, and a register that never says "this one is late" cannot show it.
REVIEW_DUE_DAYS = 7


def _as_aware(value: datetime) -> datetime:
    """SQLite hands a naive datetime back; compare it in UTC, not local time."""

    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


async def record(
    db: AsyncSession,
    *,
    incident_type: str,
    severity: str,
    occurred_at: datetime,
    description: str,
    recorded_by: int,
    patient_id: int | None = None,
    location: str | None = None,
    immediate_action: str | None = None,
) -> Incident:
    """Write an incident down. Nothing is reviewed yet; that is a second act."""

    if incident_type not in INCIDENT_TYPES:
        raise BusinessRuleException(
            f"Incident type must be one of: {', '.join(INCIDENT_TYPES)}."
        )
    if severity not in SEVERITIES:
        raise BusinessRuleException(
            f"Severity must be one of: {', '.join(SEVERITIES)}."
        )
    if not description.strip():
        raise BusinessRuleException(
            "The incident needs a description; a register of unnamed events reviews nothing."
        )

    if _as_aware(occurred_at) > datetime.now(UTC) + timedelta(minutes=1):
        raise BusinessRuleException(
            "An incident cannot have happened in the future. Check the date and time."
        )

    if patient_id is not None:
        patient = await db.get(Patient, patient_id)
        if patient is None:
            raise ResourceNotFoundException("Patient not found.")

    incident = Incident(
        patient_id=patient_id,
        incident_type=incident_type,
        severity=severity,
        occurred_at=occurred_at,
        location=location.strip() if location else None,
        description=description.strip(),
        immediate_action=immediate_action.strip() if immediate_action else None,
        status="open",
        recorded_by=recorded_by,
    )
    db.add(incident)
    await db.flush()

    await audit.record(
        db,
        activity="incident.record",
        entity_name="Incident",
        entity_id=incident.id,
        after={
            "incident_type": incident_type,
            "severity": severity,
            "patient_id": patient_id,
            "status": "open",
        },
    )
    await db.commit()
    #: Re-read the row: `created_at`/`updated_at` are server defaults, and a response
    #: model that reaches for them on an expired instance is an error, not a field.
    await db.refresh(incident)
    return incident


async def review(
    db: AsyncSession,
    *,
    incident_id: int,
    review_notes: str,
    reviewed_by: int,
    reviewed_at: datetime | None = None,
) -> Incident:
    """Look at the incident and say what was learned."""

    incident = await db.get(Incident, incident_id)
    if incident is None:
        raise ResourceNotFoundException("Incident not found.")

    if incident.status == "closed":
        raise BusinessRuleException(
            "This incident is closed. A closed review is not amended; record a new "
            "incident if something new happened."
        )
    if incident.status == "under_review":
        raise BusinessRuleException("This incident has already been reviewed.")

    if not review_notes.strip():
        raise BusinessRuleException(
            "A review says what was learned. An empty review is a tick, not a review."
        )

    incident.status = "under_review"
    incident.reviewed_by = reviewed_by
    incident.reviewed_at = reviewed_at or datetime.now(UTC)
    incident.review_notes = review_notes.strip()

    await audit.record(
        db,
        activity="incident.review",
        entity_name="Incident",
        entity_id=incident.id,
        before={"status": "open"},
        after={"status": "under_review", "reviewed_by": reviewed_by},
    )
    await db.commit()
    #: Re-read the row: `created_at`/`updated_at` are server defaults, and a response
    #: model that reaches for them on an expired instance is an error, not a field.
    await db.refresh(incident)
    return incident


async def close(
    db: AsyncSession,
    *,
    incident_id: int,
    closure_notes: str,
    closed_by: int,
    closed_at: datetime | None = None,
) -> Incident:
    """Finish the incident, with the note that says what changed."""

    incident = await db.get(Incident, incident_id)
    if incident is None:
        raise ResourceNotFoundException("Incident not found.")

    if incident.status == "closed":
        raise BusinessRuleException("This incident is already closed.")
    if incident.status != "under_review":
        raise BusinessRuleException(
            "An incident is closed after it is reviewed, not instead of it."
        )
    if not closure_notes.strip():
        raise BusinessRuleException("Say what changed before closing the incident.")

    incident.status = "closed"
    incident.closed_by = closed_by
    incident.closed_at = closed_at or datetime.now(UTC)
    incident.closure_notes = closure_notes.strip()

    await audit.record(
        db,
        activity="incident.close",
        entity_name="Incident",
        entity_id=incident.id,
        before={"status": "under_review"},
        after={"status": "closed", "closed_by": closed_by},
    )
    await db.commit()
    #: Re-read the row: `created_at`/`updated_at` are server defaults, and a response
    #: model that reaches for them on an expired instance is an error, not a field.
    await db.refresh(incident)
    return incident


async def get(db: AsyncSession, incident_id: int) -> Incident:
    incident = await db.get(Incident, incident_id)
    if incident is None:
        raise ResourceNotFoundException("Incident not found.")
    return incident


async def list_incidents(
    db: AsyncSession,
    *,
    status: str | None = None,
    severity: str | None = None,
    incident_type: str | None = None,
    limit: int = 100,
) -> list[Incident]:
    query = select(Incident).order_by(Incident.occurred_at.desc()).limit(limit)
    if status is not None:
        if status not in STATUSES:
            raise BusinessRuleException(
                f"Status must be one of: {', '.join(STATUSES)}."
            )
        query = query.where(Incident.status == status)
    if severity is not None:
        if severity not in SEVERITIES:
            raise BusinessRuleException(
                f"Severity must be one of: {', '.join(SEVERITIES)}."
            )
        query = query.where(Incident.severity == severity)
    if incident_type is not None:
        if incident_type not in INCIDENT_TYPES:
            raise BusinessRuleException(
                f"Incident type must be one of: {', '.join(INCIDENT_TYPES)}."
            )
        query = query.where(Incident.incident_type == incident_type)
    return list((await db.execute(query)).scalars().all())


async def _count(db: AsyncSession, *conditions) -> int:
    query = select(func.count()).select_from(Incident)
    for condition in conditions:
        query = query.where(condition)
    return (await db.execute(query)).scalar_one()


async def open_count(db: AsyncSession) -> int:
    """Incidents that have not been closed - what a review meeting opens with."""

    return await _count(db, Incident.status != "closed")


async def register_report(db: AsyncSession) -> dict:
    """What the register holds, and what is late.

    Counts, not rates: a hospital with two incidents is not twice as safe as one
    with four, and reporting the ratio invites exactly that reading.
    """

    now = datetime.now(UTC)
    cutoff = now - timedelta(days=REVIEW_DUE_DAYS)

    by_status = {name: await _count(db, Incident.status == name) for name in STATUSES}
    by_severity = {name: await _count(db, Incident.severity == name) for name in SEVERITIES}
    by_type = {
        name: await _count(db, Incident.incident_type == name) for name in INCIDENT_TYPES
    }

    overdue = await _count(db, Incident.status == "open", Incident.occurred_at < cutoff)

    return {
        "total": await _count(db),
        "by_status": by_status,
        "by_severity": by_severity,
        "by_type": by_type,
        "overdue_review": overdue,
        "review_due_days": REVIEW_DUE_DAYS,
        "requirement": (
            "NABH PSQ.1: incidents are recorded and reviewed. This register holds "
            "them; an incident open for more than "
            f"{REVIEW_DUE_DAYS} days is counted as overdue."
        ),
    }


__all__ = [
    "REVIEW_DUE_DAYS",
    "close",
    "get",
    "list_incidents",
    "open_count",
    "record",
    "register_report",
    "review",
]
