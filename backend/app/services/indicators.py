"""
The indicator engine.

One function per indicator, each reading the record the hospital already keeps. The
catalogue says what is counted; this counts it.

The honesty rule that shapes every function here: a ratio with an empty denominator
returns ``None``. "No admissions this month" and "0% of admissions were discharged"
are different statements, and a dashboard that shows the second when it means the
first teaches people to distrust it.

Project : Hospital Homoeopathic Management System (HHMS)
Author  : Dr. Sohil Momin
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.indicators import BY_CODE, INDICATORS
from app.models.admission import Admission
from app.models.adverse_event import AdverseEvent
from app.models.bed import Bed
from app.models.discharge import Discharge
from app.models.followup import FollowUp
from app.models.investigation import Investigation
from app.models.investigation_result import InvestigationResult
from app.models.medical_certificate import MedicalCertificate
from app.models.prescription import Prescription
from app.models.visit import Visit

#: The decisions that change a treatment (NCH Code of Ethics 31(1)).
CHANGING_DECISIONS = ("change_remedy", "stop_reassess")


def _ratio(numerator: int, denominator: int) -> float | None:
    """A ratio, or None when there is nothing to divide by."""

    if not denominator:
        return None
    return round(numerator / denominator, 4)


def _percent(numerator: int, denominator: int) -> float | None:
    if not denominator:
        return None
    return round(100 * numerator / denominator, 2)


async def _count(db: AsyncSession, model, start: datetime, end: datetime, column) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(model)
        .where(column >= start, column < end)
    )
    return result.scalar_one()


async def opd_footfall(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    return float(await _count(db, Visit, start, end, Visit.visit_datetime))


async def new_vs_followup(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    rows = await db.execute(
        select(Visit.visit_type, func.count())
        .where(Visit.visit_datetime >= start, Visit.visit_datetime < end)
        .group_by(Visit.visit_type)
    )
    counts = {str(kind).lower(): count for kind, count in rows.all()}
    return _ratio(counts.get("new", 0), counts.get("followup", counts.get("follow-up", 0)))


async def bed_occupancy(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Occupancy at the end of the period, not averaged across it."""

    active = (
        await db.execute(
            select(func.count()).select_from(Bed).where(Bed.is_active.is_(True))
        )
    ).scalar_one()
    occupied = (
        await db.execute(
            select(func.count())
            .select_from(Bed)
            .where(Bed.is_active.is_(True), Bed.occupancy_status == "occupied")
        )
    ).scalar_one()
    return _percent(occupied, active)


async def inpatients_admitted(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    return float(await _count(db, Admission, start, end, Admission.admission_datetime))


def occupied_days(
    start: datetime, end: datetime, admitted: datetime, discharged: datetime | None
) -> float:
    """How much of ``[start, end)`` one episode occupied a bed.

    This is the denominator every PSQ.3 rate is divided by, so it is one function
    in one place rather than a ``total_seconds()`` in each indicator. A bed-day is
    a bed-day whether or not the episode began or ended inside the window, so the
    four ways this is easy to get wrong are all handled here:

    * an episode admitted BEFORE the window contributes only its part inside it -
      otherwise a stay that began in March inflates April's rate;
    * a discharge AFTER the window is clipped at ``end`` - otherwise a patient
      still in the building is counted as if they had already left;
    * an episode still open (``discharged is None``, or a discharge record that was
      cancelled) occupies to ``end``, never to "now";
    * a discharge at or before ``start`` contributes nothing - not a negative
      number, and not one day. That is the ``to_moment <= from_moment`` test
      below rather than an early return, so a discharge recorded BEFORE the
      admission (bad data) also yields zero instead of a negative bed-day.
    """

    from_moment = max(admitted, start)
    to_moment = end if discharged is None else min(discharged, end)
    if to_moment <= from_moment:
        return 0.0
    return (to_moment - from_moment).total_seconds() / 86400


async def patient_days(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Bed-days occupied inside the period - the denominator the rates need.

    Only episodes that overlap the window are read, and a discharge record with
    ``discharge_status == "cancelled"`` is treated as no discharge at all: the
    episode is still open, and a cancelled record must not end a stay it never
    ended. None when the hospital had nobody admitted, because "no inpatient days"
    and "0 patient-days" are different statements.
    """

    rows = await db.execute(
        select(Admission.admission_datetime, Discharge.discharge_datetime, Discharge.discharge_status)
        .outerjoin(Discharge, Discharge.admission_id == Admission.id)
        .where(
            Admission.admission_datetime < end,
            (Discharge.discharge_datetime.is_(None))
            | (Discharge.discharge_datetime > start)
            | (Discharge.discharge_status == "cancelled"),
        )
    )
    episodes = rows.all()
    if not episodes:
        return None
    total = 0.0
    for admitted, discharged, status in episodes:
        if status == "cancelled":
            discharged = None
        total += occupied_days(start, end, admitted, discharged)
    return round(total, 2)


async def prescriptions_per_visit(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    prescriptions = await _count(
        db, Prescription, start, end, Prescription.prescription_datetime
    )
    visits = await _count(db, Visit, start, end, Visit.visit_datetime)
    return _ratio(prescriptions, visits)


async def adverse_events_reported(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    rows = await db.execute(
        select(AdverseEvent.reported, func.count())
        .where(AdverseEvent.event_datetime >= start, AdverseEvent.event_datetime < end)
        .group_by(AdverseEvent.reported)
    )
    counts = dict(rows.all())
    total = sum(counts.values())
    return _percent(counts.get(True, 0), total)


async def certificates_issued(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    return float(await _count(db, MedicalCertificate, start, end, MedicalCertificate.issued_at))


async def reason_recorded(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    changed = (
        await db.execute(
            select(func.count())
            .select_from(FollowUp)
            .where(
                FollowUp.followup_datetime >= start,
                FollowUp.followup_datetime < end,
                FollowUp.decision.in_(CHANGING_DECISIONS),
            )
        )
    ).scalar_one()
    stated = (
        await db.execute(
            select(func.count())
            .select_from(FollowUp)
            .where(
                FollowUp.followup_datetime >= start,
                FollowUp.followup_datetime < end,
                FollowUp.decision.in_(CHANGING_DECISIONS),
                FollowUp.reason_for_change.is_not(None),
                func.trim(FollowUp.reason_for_change) != "",
            )
        )
    ).scalar_one()
    return _percent(stated, changed)


async def investigations_completed(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    requested = await _count(
        db, Investigation, start, end, Investigation.requested_datetime
    )
    if not requested:
        return None

    reported = (
        await db.execute(
            select(func.count(func.distinct(InvestigationResult.investigation_id)))
            .select_from(InvestigationResult)
            .join(Investigation, Investigation.id == InvestigationResult.investigation_id)
            .where(
                Investigation.requested_datetime >= start,
                Investigation.requested_datetime < end,
            )
        )
    ).scalar_one()
    return _percent(reported, requested)


async def average_length_of_stay(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Days from admission to discharge, averaged over episodes discharged in the period."""

    rows = await db.execute(
        select(Admission.admission_datetime, Discharge.discharge_datetime)
        .join(Discharge, Discharge.admission_id == Admission.id)
        .where(
            Discharge.discharge_datetime >= start,
            Discharge.discharge_datetime < end,
            Discharge.discharge_status == "discharged",
        )
    )
    spans = [
        (discharged - admitted).total_seconds() / 86400
        for admitted, discharged in rows.all()
        if discharged and admitted
    ]
    if not spans:
        return None
    return round(sum(spans) / len(spans), 2)


async def readmissions_30d(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Admissions to the same patient within thirty days of a discharge."""

    discharged = await db.execute(
        select(Discharge.admission_id, Admission.patient_id, Discharge.discharge_datetime)
        .join(Admission, Admission.id == Discharge.admission_id)
        .where(
            Discharge.discharge_datetime >= start,
            Discharge.discharge_datetime < end,
            Discharge.discharge_status == "discharged",
        )
    )
    episodes = discharged.all()
    if not episodes:
        return None

    readmitted = 0
    for _admission_id, patient_id, discharged_at in episodes:
        later = await db.execute(
            select(func.count())
            .select_from(Admission)
            .where(
                Admission.patient_id == patient_id,
                Admission.admission_datetime > discharged_at,
                Admission.admission_datetime <= discharged_at + timedelta(days=30),
            )
        )
        if later.scalar_one():
            readmitted += 1
    return _percent(readmitted, len(episodes))


async def _outcome_share(db: AsyncSession, start: datetime, end: datetime, outcome: str) -> float | None:
    """Share of discharged episodes with one outcome, over those with any outcome.

    The denominator is episodes whose outcome was recorded, not every discharge: an
    episode nobody classified has an unknown outcome, and counting it as 'not dead'
    would make mortality fall as record-keeping got worse.
    """

    rows = await db.execute(
        select(Discharge.discharge_outcome, func.count())
        .where(
            Discharge.discharge_datetime >= start,
            Discharge.discharge_datetime < end,
            Discharge.discharge_status == "discharged",
            Discharge.discharge_outcome.is_not(None),
        )
        .group_by(Discharge.discharge_outcome)
    )
    counts = {name: count for name, count in rows.all()}
    return _percent(counts.get(outcome, 0), sum(counts.values()))


async def inpatient_mortality(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    return await _outcome_share(db, start, end, "expired")


async def discharge_against_advice(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    return await _outcome_share(db, start, end, "against_advice")


COMPUTERS = {
    "opd_footfall": opd_footfall,
    "new_vs_followup": new_vs_followup,
    "bed_occupancy": bed_occupancy,
    "inpatients_admitted": inpatients_admitted,
    "patient_days": patient_days,
    "prescriptions_per_visit": prescriptions_per_visit,
    "adverse_events_reported": adverse_events_reported,
    "certificates_issued": certificates_issued,
    "reason_recorded": reason_recorded,
    "average_length_of_stay": average_length_of_stay,
    "readmissions_30d": readmissions_30d,
    "inpatient_mortality": inpatient_mortality,
    "discharge_against_advice": discharge_against_advice,
    "investigations_completed": investigations_completed,
}


async def compute(db: AsyncSession, code: str, start: datetime, end: datetime) -> dict:
    """One indicator's value for a period, with its definition attached."""

    indicator = BY_CODE[code]
    value = await COMPUTERS[code](db, start, end)
    return {
        "code": indicator.code,
        "name": indicator.name,
        "numerator": indicator.numerator,
        "denominator": indicator.denominator,
        "unit": indicator.unit,
        "standard": indicator.standard,
        "group": indicator.group,
        "value": value,
        # None is not zero: it means there was nothing to divide by.
        "available": value is not None,
    }


def month_periods(end: datetime, months: int) -> list[tuple[datetime, datetime]]:
    """Whole calendar months ending with the month that contains ``end``.

    A trend is read month by month because that is the grain a hospital reports at,
    and because a rolling thirty days makes two adjacent points share most of their
    data - which draws a smooth line that hides every real change.
    """

    periods: list[tuple[datetime, datetime]] = []
    year, month = end.year, end.month
    for _ in range(months):
        first = datetime(year, month, 1, tzinfo=end.tzinfo or UTC)
        if month == 12:
            following = datetime(year + 1, 1, 1, tzinfo=end.tzinfo or UTC)
        else:
            following = datetime(year, month + 1, 1, tzinfo=end.tzinfo or UTC)
        periods.append((first, following))
        month -= 1
        if month == 0:
            month, year = 12, year - 1
    return list(reversed(periods))


async def series(
    db: AsyncSession, code: str, end: datetime, months: int = 6
) -> list[dict]:
    """One indicator, month by month, oldest first."""

    indicator = BY_CODE[code]
    points = []
    for start, finish in month_periods(end, months):
        value = await COMPUTERS[code](db, start, finish)
        points.append(
            {
                "start": start.date().isoformat(),
                "end": finish.date().isoformat(),
                "value": value,
                "available": value is not None,
            }
        )
    return points


async def compute_all(db: AsyncSession, start: datetime, end: datetime) -> list[dict]:
    return [await compute(db, indicator.code, start, end) for indicator in INDICATORS]


__all__ = ["COMPUTERS", "compute", "compute_all", "month_periods", "series"]
