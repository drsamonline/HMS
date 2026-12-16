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

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.indicators import BY_CODE, INDICATORS
from app.models.admission import Admission
from app.models.adverse_event import AdverseEvent
from app.models.bed import Bed
from app.models.consent import Consent
from app.models.device_day import DeviceDay
from app.models.discharge import Discharge
from app.models.feedback import Feedback
from app.models.followup import FollowUp
from app.models.hand_hygiene_observation import HandHygieneObservation
from app.models.incident import Incident
from app.models.infection_event import InfectionEvent
from app.models.investigation import Investigation
from app.models.investigation_result import InvestigationResult
from app.models.medical_certificate import MedicalCertificate
from app.models.prescription import Prescription
from app.models.theatre_case import TheatreCase
from app.models.visit import Visit

#: The decisions that change a treatment (NCH Code of Ethics 31(1)).
CHANGING_DECISIONS = ("change_remedy", "stop_reassess")

#: How soon after a first operation a second one on the same admission is a return.
#: Thirty days is the window this product already uses for unplanned re-admission,
#: so the two "came back" figures mean the same thing by "came back".
THEATRE_RETURN_WINDOW_DAYS = 30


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


#: An admission in one of these states never occupied a bed, so it is not bed-days.
NEVER_ADMITTED = ("cancelled", "canceled", "void")


def _as_aware(value: datetime, like: datetime) -> datetime:
    """``value`` in the same awareness as the period bounds.

    SQLite hands back a naive datetime for a column declared timezone-aware, and the
    period bounds arrive aware. Comparing the two raises ``TypeError: can't compare
    offset-naive and offset-aware datetimes`` - in production, not in a test that
    seeded aware rows. The stored value is taken to be in the period's timezone, and
    nothing is shifted.
    """

    if (value.tzinfo is None) == (like.tzinfo is None):
        return value
    if like.tzinfo is None:
        return value.replace(tzinfo=None)
    return value.replace(tzinfo=like.tzinfo)


def bed_days(
    episodes: list[tuple[datetime, datetime | None]], start: datetime, end: datetime
) -> float | None:
    """Bed-days the episodes occupy inside ``[start, end)``.

    The part of an episode that falls inside the period is what counts, because a
    patient admitted in March and discharged in April occupied a bed in both months
    and neither month may claim the whole stay. An episode with no discharge has not
    stopped occupying a bed: it runs to the end of the period, which is why this
    figure can be computed for the current month at all.

    ``None`` when the period is empty or inverted - there is no window to measure -
    and ``0.0`` when the window is real and no bed was occupied in it. Those are
    different statements, and a rate divides by this figure: dividing by ``None``
    must fail loudly, dividing by zero must return no rate.
    """

    if end <= start:
        return None
    total = 0.0
    for admitted, discharged in episodes:
        if admitted is None:
            continue
        began = max(_as_aware(admitted, start), start)
        if discharged is None:
            finished = end
        else:
            finished = min(_as_aware(discharged, start), end)
        if finished <= began:
            continue
        total += (finished - began).total_seconds() / 86400
    return round(total, 2)


async def patient_days(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Inpatient bed-days inside the period: the denominator PSQ.3 rates divide by.

    Falls, pressure ulcers and device infections are reported per 1,000 patient-days,
    so a hospital cannot report a rate at all until it can count the days. This reads
    the admission and discharge records the hospital already keeps; a discharge whose
    ``discharge_status`` is not ``discharged`` (a cancelled record) does not end the
    episode, because the patient did not leave when that row says.
    """

    rows = await db.execute(
        select(
            Admission.admission_datetime,
            Admission.admission_status,
            Discharge.discharge_datetime,
            Discharge.discharge_status,
        )
        .select_from(Admission)
        .outerjoin(Discharge, Discharge.admission_id == Admission.id)
        .where(Admission.admission_datetime < end)
    )
    episodes: list[tuple[datetime, datetime | None]] = []
    for admitted, status, discharged_at, discharge_status in rows.all():
        if str(status or "").lower() in NEVER_ADMITTED:
            continue
        ended = (
            discharged_at
            if discharged_at is not None and str(discharge_status or "").lower() == "discharged"
            else None
        )
        episodes.append((admitted, ended))
    return bed_days(episodes, start, end)


def device_days_from_census(
    entries: list[tuple[datetime, bool]], start: datetime, end: datetime
) -> float | None:
    """Device-days the census records inside ``[start, end)``.

    ``entries`` is one pair per census row - the day it describes, and whether the
    patient was on this particular device that day. Two statements that a report must
    not confuse, and which a naive count does confuse:

    * **No census rows at all is ``None``, not ``0``.** A ward where nobody was on a
      ventilator and a ward where nobody counted look identical if both print zero, and
      only one of them is a fact. ``None`` says "nothing was recorded", which is what
      an unkept census is.
    * **Rows that all say "no device" is ``0.0``.** The census was kept, the patient was
      on nothing, and the rate that divides by this is genuinely zero-risk rather than
      unknown.

    An inverted period is ``None`` as well: there is no window to measure.
    """

    if end <= start:
        return None
    inside = [
        on_device
        for day, on_device in entries
        if start <= _as_aware(day, start) < end
    ]
    if not inside:
        return None
    return float(sum(1 for on_device in inside if on_device))


async def _device_days(db: AsyncSession, start: datetime, end: datetime, device) -> float | None:
    """One device's census days, read from ``DeviceDay``."""

    if end <= start:
        return None
    rows = await db.execute(
        select(DeviceDay.census_date, device).where(
            DeviceDay.census_date >= start, DeviceDay.census_date < end
        )
    )
    return device_days_from_census(
        [(day, bool(flag)) for day, flag in rows.all()], start, end
    )


async def ventilator_days(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Ventilator-days: the denominator a VAP rate divides by."""

    return await _device_days(db, start, end, DeviceDay.ventilator)


async def catheter_days(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Urinary catheter-days: the denominator a CAUTI rate divides by."""

    return await _device_days(db, start, end, DeviceDay.urinary_catheter)


async def central_line_days(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Central line-days: the denominator a bloodstream-infection rate divides by."""

    return await _device_days(db, start, end, DeviceDay.central_line)


#: Each infection site whose rate divides by a device-day denominator.
#:
#: A site with no device is deliberately absent: a rate with a denominator nobody can
#: count is a number nobody can check. Surgical site infection is that site, and since
#: B126 the denominator it needs does exist - procedures, not device-days - so it is
#: declared separately as `SSI_SITE` rather than here, where a caller would divide it by
#: a device nobody was on.
INFECTION_RATES: dict[str, str] = {
    "vap": "ventilator_days",
    "cauti": "catheter_days",
    "bsi": "central_line_days",
}

#: The one infection site counted against procedures performed rather than device-days.
SSI_SITE = "ssi"

#: Surgical site infections are reported per 100 operations, the way SSI is reported
#: elsewhere; the device-associated rates are per 1,000 device-days.
SSI_PER_PROCEDURES = 100

_DEVICE_COLUMNS = {
    "ventilator_days": DeviceDay.ventilator,
    "catheter_days": DeviceDay.urinary_catheter,
    "central_line_days": DeviceDay.central_line,
}

#: The indicators whose report carries its own numerator and denominator, not just the
#: quotient. Filled below, once the readers it delegates to exist.
INFECTION_PARTS: dict[str, Callable[..., Awaitable[dict]]] = {}


def device_associated_rate(cases: int, device_days: float | None) -> float | None:
    """Infections per 1,000 device-days, or ``None`` when there is nothing to divide by.

    Three statements that must not print the same number:

    * **No census is ``None``.** ``device_days`` is ``None`` when the census was never
      kept. A ward nobody counted is not a ward with no infection.
    * **No exposure is ``None`` too.** Zero device-days means nobody was on the device,
      so there is no rate: ``0.0`` would read as a perfect ward rather than an empty
      one, and a case recorded against zero exposure is a data problem for a person to
      resolve, not a rate for a dashboard.
    * **A real zero is ``0.0``.** No cases over a denominator that exists is exactly
      the number a hospital wants to see.
    """

    if device_days is None or device_days <= 0:
        return None
    return round(1000 * cases / device_days, 2)


def count_infection_cases(
    events: list[tuple[datetime, str]], site: str, start: datetime, end: datetime
) -> int:
    """Cases recorded for one site with an onset inside ``[start, end)``.

    ``events`` is one pair per register row - the onset day, and the site. The count is
    of **recorded** cases, so a register that was never kept reads as zero and this
    function cannot tell that apart from a month with no infection. That is why the
    rate's availability is decided by its denominator and not by this count, and why
    the report carries the case count and the exposure separately.
    """

    if end <= start:
        return 0
    return sum(
        1
        for day, event_site in events
        if event_site == site and start <= _as_aware(day, start) < end
    )


async def _infection_cases(
    db: AsyncSession, start: datetime, end: datetime, site: str
) -> int:
    """One site's cases, read from the register."""

    if end <= start:
        return 0
    rows = await db.execute(
        select(InfectionEvent.onset_date, InfectionEvent.site).where(
            InfectionEvent.site == site,
            InfectionEvent.onset_date >= start,
            InfectionEvent.onset_date < end,
        )
    )
    return count_infection_cases(
        [(day, recorded_site) for day, recorded_site in rows.all()], site, start, end
    )


async def _infection_parts(
    db: AsyncSession, start: datetime, end: datetime, site: str
) -> dict:
    """The two halves behind one infection rate, read once.

    A rate is a quotient, and a quotient printed alone cannot be checked: 0.0 per 1,000
    device-days is a ward that had no infection over a real exposure, and it is also
    what a rate looks like when nobody was on the device. `count_infection_cases` has
    always said "the report carries the case count and the exposure separately"; this
    is the function that supplies both, so `compute()` can print them beside the rate.

    Read together, never separately: the value and its two halves come from one call,
    so a report cannot show a rate computed against one denominator beside an exposure
    read a moment later.
    """

    cases = await _infection_cases(db, start, end, site)
    if site == SSI_SITE:
        exposure = await theatre_cases(db, start, end)
        exposure_name, per = "procedures", SSI_PER_PROCEDURES
    else:
        column = INFECTION_RATES[site]
        exposure = await _device_days(db, start, end, _DEVICE_COLUMNS[column])
        exposure_name, per = column, 1000
    return {
        "cases": cases,
        "exposure": exposure,
        "exposure_name": exposure_name,
        "per": per,
    }


def _rate_from_parts(parts: dict) -> float | None:
    """The quotient of one parts pair, by the denominator it actually divides by."""

    if parts["per"] == SSI_PER_PROCEDURES:
        return procedure_associated_rate(parts["cases"], parts["exposure"])
    return device_associated_rate(parts["cases"], parts["exposure"])


async def vap_rate(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Ventilator-associated pneumonia, per 1,000 ventilator-days."""

    return _rate_from_parts(await _infection_parts(db, start, end, "vap"))


async def cauti_rate(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Catheter-associated urinary infection, per 1,000 catheter-days."""

    return _rate_from_parts(await _infection_parts(db, start, end, "cauti"))


async def bsi_rate(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Bloodstream infection, per 1,000 central-line days."""

    return _rate_from_parts(await _infection_parts(db, start, end, "bsi"))


def procedure_associated_rate(cases: int, procedures: int | None) -> float | None:
    """Surgical site infections per 100 procedures, or ``None`` with nothing to divide by.

    The same three states the device-associated rate holds, because a rate has them
    whichever denominator it uses:

    * **No procedures is ``None``.** `theatre_cases` cannot tell a theatre list that was
      never kept from a month with no operations, so a zero is read as "no exposure"
      rather than as a clean record.
    * **A real zero is ``0.0``.** Procedures performed and no infection is exactly the
      number a hospital wants to see.
    """

    if procedures is None or procedures <= 0:
        return None
    return round(SSI_PER_PROCEDURES * cases / procedures, 2)


async def ssi_rate(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Surgical site infection, per 100 procedures performed in the period.

    The numerator is every register row at site ``ssi`` whose onset falls inside the
    period; the denominator is `theatre_cases` - the operations that actually ran.
    The two halves are not the same population, and that is not a defect to smooth
    over: an infection that begins this month may follow an operation performed last
    month, exactly as `return_to_theatre` counts a return against the operation before
    it. Both counts stay reportable beside the rate so the mismatch is visible.
    """

    return _rate_from_parts(await _infection_parts(db, start, end, SSI_SITE))


#: One entry per infection rate: the same read `compute()` uses, so the halves and the
#: quotient cannot come from two different moments.
INFECTION_PARTS.update(
    {
        "vap_rate": lambda db, start, end: _infection_parts(db, start, end, "vap"),
        "cauti_rate": lambda db, start, end: _infection_parts(db, start, end, "cauti"),
        "bsi_rate": lambda db, start, end: _infection_parts(db, start, end, "bsi"),
        "ssi_rate": lambda db, start, end: _infection_parts(db, start, end, SSI_SITE),
    }
)


def count_incidents(
    rows: list[tuple[datetime, str, str, str]],
    start: datetime,
    end: datetime,
    *,
    category: str | None = None,
    severity: str | None = None,
    person_kind: str | None = None,
) -> int:
    """Incidents recorded inside ``[start, end)`` that match a filter.

    ``rows`` is one tuple per register row - the incident date, the category, the
    severity and who it happened to. Filters left as ``None`` are not applied, so a
    caller counts one category, one severity, one person kind, or any combination.

    This counts what was **recorded**. A register nobody opened reads as zero and this
    function cannot tell that apart from a month with no incidents - which is why the
    three rates divide by bed-days (a denominator that says whether anybody was
    counted at all) and why the plain counts are reported as counts, not as rates.
    """

    if end <= start:
        return 0
    return sum(
        1
        for occurred, row_category, row_severity, row_person_kind in rows
        if start <= _as_aware(occurred, start) < end
        and (category is None or row_category == category)
        and (severity is None or row_severity == severity)
        and (person_kind is None or row_person_kind == person_kind)
    )


async def _incidents(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    *,
    category: str | None = None,
    severity: str | None = None,
    person_kind: str | None = None,
) -> int:
    """One filtered count, read from the incident register."""

    if end <= start:
        return 0
    statement = select(
        Incident.occurred_at, Incident.category, Incident.severity, Incident.person_kind
    ).where(Incident.occurred_at >= start, Incident.occurred_at < end)
    if category is not None:
        statement = statement.where(Incident.category == category)
    if severity is not None:
        statement = statement.where(Incident.severity == severity)
    if person_kind is not None:
        statement = statement.where(Incident.person_kind == person_kind)
    rows = await db.execute(statement)
    return count_incidents(
        [tuple(row) for row in rows.all()],
        start,
        end,
        category=category,
        severity=severity,
        person_kind=person_kind,
    )


def incident_rate(cases: int, days: float | None) -> float | None:
    """Incidents per 1,000 patient bed-days, or ``None`` when there is nothing to divide by.

    The same three states the infection rates hold to:

    * **No bed-days is ``None``.** ``patient_days`` is ``None`` when no episode was
      ever admitted or the period is inverted; a hospital that recorded no inpatient
      day is not a hospital with no falls.
    * **Zero bed-days is ``None`` too.** Nobody in a bed is no exposure, and ``0.0``
      would read as a perfect ward rather than an empty one.
    * **A real zero is ``0.0``.** No incident over a denominator that exists is
      exactly the number a hospital wants to see, and suppressing it would hide the
      one result the register exists to make visible.
    """

    if days is None or days <= 0:
        return None
    return round(1000 * cases / days, 2)


async def _incident_rate(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    *,
    category: str,
    person_kind: str = "patient",
) -> float | None:
    """One category's incidents over the bed-days they are reported per 1,000 of."""

    cases = await _incidents(
        db, start, end, category=category, person_kind=person_kind
    )
    return incident_rate(cases, await patient_days(db, start, end))


async def patient_falls(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Patient falls, per 1,000 inpatient bed-days."""

    return await _incident_rate(db, start, end, category="fall")


async def pressure_ulcers(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Pressure ulcers recorded in the period, per 1,000 inpatient bed-days."""

    return await _incident_rate(db, start, end, category="pressure_ulcer")


async def medication_errors(db: AsyncSession, start: datetime, end: datetime) -> float | None:
    """Medication errors recorded in the period, per 1,000 inpatient bed-days."""

    return await _incident_rate(db, start, end, category="medication_error")


async def sentinel_events(db: AsyncSession, start: datetime, end: datetime) -> int:
    """Incidents registered at severity ``sentinel``, whoever they happened to."""

    return await _incidents(db, start, end, severity="sentinel")


async def wrong_patient_events(db: AsyncSession, start: datetime, end: datetime) -> int:
    """Incidents recorded in category ``wrong_patient``."""

    return await _incidents(db, start, end, category="wrong_patient")


async def look_alike_sound_alike(db: AsyncSession, start: datetime, end: datetime) -> int:
    """Look-alike/sound-alike medicine confusions recorded in the period."""

    return await _incidents(db, start, end, category="look_alike_sound_alike")


async def needle_stick_injuries(db: AsyncSession, start: datetime, end: datetime) -> int:
    """Needle-stick and sharps injuries recorded against a staff member."""

    return await _incidents(
        db, start, end, category="needle_stick", person_kind="staff"
    )


async def staff_injury_reports(db: AsyncSession, start: datetime, end: datetime) -> int:
    """Every incident recorded against a staff member, in any category.

    A count, not a rate: this product keeps no staff-day denominator, and a rate over
    a denominator nobody counts is a number nobody can check.
    """

    return await _incidents(db, start, end, person_kind="staff")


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


def hand_hygiene_compliance_from_sessions(
    sessions: list[tuple[datetime, int, int]], start: datetime, end: datetime
) -> float | None:
    """Hand hygiene compliance in ``[start, end)``, as a percentage, or ``None``.

    ``sessions`` is one triple per audit row - the day the session was held, the
    opportunities the observer counted and how many of those were compliant.

    Three statements that must not print the same number:

    * **No audit rows is ``None``.** A ward nobody audited is not a ward that washes
      its hands; ``0.0`` would read as total non-compliance by staff who were never
      watched, and ``100.0`` as a perfect ward. Neither is a fact.
    * **Zero opportunities is ``None`` too.** A session that recorded nobody in the bay
      is a real observation, but it is not an exposure: a rate over zero opportunities
      is 0/0, and the honest answer is that there is nothing to divide.
    * **A real zero is ``0.0``.** An audit that watched ten moments and saw none
      performed is the number a hospital most needs to see, and it must not be
      suppressed.

    An inverted period is ``None`` as well: there is no window to measure.
    """

    if end <= start:
        return None
    opportunities = 0
    compliant = 0
    for day, seen, performed in sessions:
        if start <= _as_aware(day, start) < end:
            opportunities += seen
            compliant += performed
    if opportunities <= 0:
        return None
    return round(100 * compliant / opportunities, 2)


async def hand_hygiene_compliance(
    db: AsyncSession, start: datetime, end: datetime
) -> float | None:
    """Hand hygiene compliance, read from the audit register."""

    if end <= start:
        return None
    rows = await db.execute(
        select(
            HandHygieneObservation.observed_on,
            HandHygieneObservation.opportunities,
            HandHygieneObservation.compliant,
        ).where(
            HandHygieneObservation.observed_on >= start,
            HandHygieneObservation.observed_on < end,
        )
    )
    return hand_hygiene_compliance_from_sessions(
        [(day, seen, performed) for day, seen, performed in rows.all()], start, end
    )


def consent_coverage(
    episodes: list[int], consented: list[int] | set[int]
) -> float | None:
    """Share of discharged inpatient episodes with a consent on file, or ``None``.

    ``episodes`` is one admission id per episode discharged in the period, and
    ``consented`` the admissions that carry at least one consent row.

    Three statements that must not print the same number:

    * **No episodes is ``None``.** A month with no discharge is not a month in which
      nobody consented; there is no denominator to divide.
    * **Episodes with no consent at all is ``0.0``.** Every episode discharged and not
      one consent on file is the figure a records audit exists to surface.
    * **A real share is reported**, rounded, and it counts a consent in *any* status -
      a refused consent is a documented decision, and the register's job is the record,
      not the answer.

    An inverted period is ``None``: there is no window to measure.
    """

    if not episodes:
        return None
    consented_ids = set(consented)
    covered = sum(1 for episode in episodes if episode in consented_ids)
    return round(100 * covered / len(episodes), 2)


async def consent_coverage_inpatient(
    db: AsyncSession, start: datetime, end: datetime
) -> float | None:
    """Consent coverage for the inpatient episodes discharged in the period."""

    if end <= start:
        return None
    rows = await db.execute(
        select(Discharge.admission_id).where(
            Discharge.discharge_datetime >= start,
            Discharge.discharge_datetime < end,
            Discharge.discharge_status == "discharged",
        )
    )
    episodes = [admission_id for (admission_id,) in rows.all()]
    if not episodes:
        return None
    consents = await db.execute(
        select(Consent.admission_id)
        .where(Consent.admission_id.in_(episodes))
        .distinct()
    )
    return consent_coverage(episodes, [admission_id for (admission_id,) in consents.all()])


def count_consents(
    rows: list[tuple[datetime, str]],
    start: datetime,
    end: datetime,
    *,
    statuses: tuple[str, ...] | None = None,
) -> int:
    """Consent rows recorded inside ``[start, end)``, optionally of some statuses.

    ``rows`` is one pair per register row - when the decision was recorded and its
    status. This counts what was **recorded**: a register nobody opened reads as zero,
    which is why the coverage indicator divides by discharges rather than standing
    alone as a count.
    """

    if end <= start:
        return 0
    return sum(
        1
        for consent_at, status in rows
        if start <= _as_aware(consent_at, start) < end
        and (statuses is None or status in statuses)
    )


async def _consents(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    *,
    statuses: tuple[str, ...] | None = None,
) -> int:
    """One filtered count, read from the consent register."""

    if end <= start:
        return 0
    statement = select(Consent.consent_at, Consent.status).where(
        Consent.consent_at >= start, Consent.consent_at < end
    )
    if statuses is not None:
        statement = statement.where(Consent.status.in_(statuses))
    rows = await db.execute(statement)
    return count_consents([tuple(row) for row in rows.all()], start, end, statuses=statuses)


async def consents_recorded(db: AsyncSession, start: datetime, end: datetime) -> int:
    """Every consent row recorded in the period, in any status."""

    return await _consents(db, start, end)


async def consent_refusals(db: AsyncSession, start: datetime, end: datetime) -> int:
    """Consents refused, or given and later withdrawn, in the period.

    A refusal and a withdrawal are different decisions and the same fact for this
    indicator: neither is a consent the hospital may rely on. The register keeps them
    apart, and the counts can be split later without a schema change.
    """

    return await _consents(db, start, end, statuses=("refused", "withdrawn"))


def satisfaction_mean(ratings: list[int]) -> float | None:
    """The mean rating, or ``None`` when nobody rated anything.

    One number, and the count it averaged is reported beside it by the catalogue:

    * **No ratings is ``None``.** A register nobody rated is not a ward that scored
      zero; there is nothing to average.
    * **A mean over the rows that carried a rating**, rounded. Complaints that arrived
      unrated are not zeros and are not averaged as zeros - that would report a
      dissatisfaction nobody expressed.
    """

    if not ratings:
        return None
    return round(sum(ratings) / len(ratings), 2)


def count_feedback(
    rows: list[tuple[datetime, str]],
    start: datetime,
    end: datetime,
    *,
    types: tuple[str, ...] | None = None,
) -> int:
    """Feedback rows received inside ``[start, end)``, optionally of some types.

    ``rows`` is one pair per register row - when it was received and what kind it was.
    This counts what was **recorded**: a register nobody opened reads as zero, which is
    why the satisfaction figure reports the number of ratings it averaged.
    """

    if end <= start:
        return 0
    return sum(
        1
        for received_at, feedback_type in rows
        if start <= _as_aware(received_at, start) < end
        and (types is None or feedback_type in types)
    )


def count_resolutions(rows: list[datetime], start: datetime, end: datetime) -> int:
    """Complaint resolutions dated inside ``[start, end)``.

    A resolution is counted in the month it was closed, not the month the complaint
    arrived - the work happened when it was closed. A complaint closed outside the
    period is not this month's resolution.
    """

    if end <= start:
        return 0
    return sum(1 for resolved_at in rows if start <= _as_aware(resolved_at, start) < end)


def resolution_rate(received: int, resolved: int) -> float | None:
    """Complaints resolved against complaints received, as a percentage, or ``None``.

    * **No complaints received is ``None``.** A month nobody complained in is not a
      month in which nothing was resolved; there is no denominator to divide.
    * **A real share is reported**, rounded - and it can read above 100, because the
      two halves are counted over different events: a month that clears a backlog
      closes complaints received in earlier months. Both counts are reported beside
      the rate for exactly that reason, and this is not a defect to be smoothed away.
    """

    if received <= 0:
        return None
    return round(100 * resolved / received, 2)


async def patient_satisfaction(
    db: AsyncSession, start: datetime, end: datetime
) -> float | None:
    """The mean rating of the feedback received in the period, out of five."""

    if end <= start:
        return None
    rows = await db.execute(
        select(Feedback.rating).where(
            Feedback.received_at >= start,
            Feedback.received_at < end,
            Feedback.rating.is_not(None),
        )
    )
    return satisfaction_mean([rating for (rating,) in rows.all()])


async def _feedback(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    *,
    types: tuple[str, ...] | None = None,
) -> int:
    """One filtered count, read from the feedback register."""

    if end <= start:
        return 0
    statement = select(Feedback.received_at, Feedback.feedback_type).where(
        Feedback.received_at >= start, Feedback.received_at < end
    )
    if types is not None:
        statement = statement.where(Feedback.feedback_type.in_(types))
    rows = await db.execute(statement)
    return count_feedback([tuple(row) for row in rows.all()], start, end, types=types)


async def complaints_received(db: AsyncSession, start: datetime, end: datetime) -> int:
    """Every complaint received in the period, in any status."""

    return await _feedback(db, start, end, types=("complaint",))


async def complaints_resolved(db: AsyncSession, start: datetime, end: datetime) -> int:
    """Every complaint resolved in the period, whenever it was received."""

    if end <= start:
        return 0
    rows = await db.execute(
        select(Feedback.resolved_at).where(
            Feedback.feedback_type == "complaint",
            Feedback.resolved_at.is_not(None),
        )
    )
    return count_resolutions([resolved_at for (resolved_at,) in rows.all()], start, end)


async def complaint_resolution_rate(
    db: AsyncSession, start: datetime, end: datetime
) -> float | None:
    """Complaints resolved in the period against complaints received in it."""

    if end <= start:
        return None
    received = await complaints_received(db, start, end)
    resolved = await complaints_resolved(db, start, end)
    return resolution_rate(received, resolved)



def theatre_minutes(rows: list[tuple[datetime, datetime]]) -> int:
    """Whole minutes in a list of windows.

    A window that ends before it starts contributes nothing rather than a negative
    number: it is a data error, and letting it subtract from the total would hide it
    behind a smaller figure that still looked like a measurement.
    """

    total = 0
    for start, end in rows:
        if start is None or end is None:
            continue
        seconds = (end - start).total_seconds()
        if seconds > 0:
            total += int(seconds // 60)
    return total


def utilisation_rate(booked: int, used: int) -> float | None:
    """Used minutes as a share of booked minutes, as a percentage, or ``None``.

    This is **booked** time, not the theatre's opening hours: HHMS keeps no theatre
    session calendar, so it cannot say how much of a day the room stood available. What
    it can say is how much of the time the hospital booked was actually used, and a
    cancelled case therefore lowers the figure - its slot was booked and idle, which is
    the waste a utilisation figure exists to show.

    * **No booked minutes is ``None``.** A month with no list is not a month of idle
      theatres; there is nothing to divide.
    * **Above 100 is possible and is not smoothed.** A list that ran over its slots used
      more time than it booked, and rounding that to 100 would hide the overrun.
    """

    if booked <= 0:
        return None
    return round(100 * used / booked, 2)


def cancellation_rate(performed: int, cancelled: int) -> float | None:
    """Cancellations as a share of the cases decided in the period, as a percentage.

    The denominator is cases that were **decided** - performed or cancelled. A case
    still sitting as ``scheduled`` is not a cancellation and not a success; counting it
    either way would move the rate on the strength of a booking nobody has attended yet.

    * **Nothing decided is ``None``.** A list that holds only future bookings reports
      no cancellation rate, because none has happened.
    """

    decided = performed + cancelled
    if decided <= 0:
        return None
    return round(100 * cancelled / decided, 2)


def count_returns(
    cases: list[tuple[int | None, datetime]],
    start: datetime,
    end: datetime,
    *,
    window_days: int = THEATRE_RETURN_WINDOW_DAYS,
) -> int:
    """Cases in the period that are a second operation on the same admission.

    ``cases`` is one pair per performed case - the admission it belongs to and when it
    started - and it must include the earlier operations too, because a return is only
    a return against something. Three cases on one admission inside the window are two
    returns, each measured against the operation before it.

    A case with no admission cannot be judged: this product does not know it is the
    same episode, so it is not counted as a return, and it is not counted as a first
    operation either.
    """

    if end <= start:
        return 0
    by_admission: dict[int, list[datetime]] = {}
    for admission_id, started in cases:
        if admission_id is None or started is None:
            continue
        by_admission.setdefault(admission_id, []).append(_as_aware(started, start))

    window = timedelta(days=window_days).total_seconds()
    returns = 0
    for starts in by_admission.values():
        ordered = sorted(starts)
        for previous, current in zip(ordered, ordered[1:], strict=False):
            if start <= current < end and (current - previous).total_seconds() <= window:
                returns += 1
    return returns


async def _theatre_decided(
    db: AsyncSession, start: datetime, end: datetime
) -> tuple[int, int]:
    """Performed and cancelled cases **booked** into the period, in that order."""

    if end <= start:
        return 0, 0
    rows = await db.execute(
        select(TheatreCase.status, func.count())
        .where(
            TheatreCase.scheduled_start >= start,
            TheatreCase.scheduled_start < end,
            TheatreCase.status.in_(("performed", "cancelled")),
        )
        .group_by(TheatreCase.status)
    )
    counts = {str(status): count for status, count in rows.all()}
    return counts.get("performed", 0), counts.get("cancelled", 0)


async def theatre_cases(db: AsyncSession, start: datetime, end: datetime) -> int:
    """Procedures that actually ran in the period.

    This is the denominator the infection family has named as missing since B121: a
    surgical site infection divides by operations performed, and this counts them. A
    cancelled case did not open a wound and is not one.
    """

    if end <= start:
        return 0
    result = await db.execute(
        select(func.count())
        .select_from(TheatreCase)
        .where(
            TheatreCase.status == "performed",
            TheatreCase.actual_start >= start,
            TheatreCase.actual_start < end,
        )
    )
    return result.scalar_one()


async def theatre_utilisation(
    db: AsyncSession, start: datetime, end: datetime
) -> float | None:
    """Booked minutes used, over booked minutes, for the cases booked into the period."""

    if end <= start:
        return None
    rows = await db.execute(
        select(
            TheatreCase.scheduled_start,
            TheatreCase.scheduled_end,
            TheatreCase.actual_start,
            TheatreCase.actual_end,
        ).where(
            TheatreCase.scheduled_start >= start,
            TheatreCase.scheduled_start < end,
        )
    )
    booked: list[tuple[datetime, datetime]] = []
    used: list[tuple[datetime, datetime]] = []
    for scheduled_start, scheduled_end, actual_start, actual_end in rows.all():
        booked.append((scheduled_start, scheduled_end))
        if actual_start is not None and actual_end is not None:
            used.append((actual_start, actual_end))
    return utilisation_rate(theatre_minutes(booked), theatre_minutes(used))


async def theatre_cancellations(db: AsyncSession, start: datetime, end: datetime) -> int:
    """Booked cases that were cancelled in the period, whenever the decision was taken."""

    if end <= start:
        return 0
    result = await db.execute(
        select(func.count())
        .select_from(TheatreCase)
        .where(
            TheatreCase.status == "cancelled",
            TheatreCase.scheduled_start >= start,
            TheatreCase.scheduled_start < end,
        )
    )
    return result.scalar_one()


async def theatre_cancellation_rate(
    db: AsyncSession, start: datetime, end: datetime
) -> float | None:
    """Cancellations over the cases decided in the period."""

    performed, cancelled = await _theatre_decided(db, start, end)
    return cancellation_rate(performed, cancelled)


async def _theatre_return_rows(
    db: AsyncSession,
) -> list[tuple[int | None, datetime]]:
    """Every performed case that names an admission, whenever it ran."""

    rows = await db.execute(
        select(TheatreCase.admission_id, TheatreCase.actual_start).where(
            TheatreCase.status == "performed",
            TheatreCase.admission_id.is_not(None),
        )
    )
    return [tuple(row) for row in rows.all()]


async def return_to_theatre(db: AsyncSession, start: datetime, end: datetime) -> int:
    """Operations in the period that were a return to theatre on the same admission."""

    return count_returns(await _theatre_return_rows(db), start, end)


async def return_to_theatre_rate(
    db: AsyncSession, start: datetime, end: datetime
) -> float | None:
    """Returns over the procedures performed in the period.

    Both halves are reported beside it, because they are not the same population: a
    return counted here may follow an operation performed last month.
    """

    if end <= start:
        return None
    performed = await theatre_cases(db, start, end)
    returns = await return_to_theatre(db, start, end)
    return _percent(returns, performed)


COMPUTERS = {
    "opd_footfall": opd_footfall,
    "new_vs_followup": new_vs_followup,
    "bed_occupancy": bed_occupancy,
    "inpatients_admitted": inpatients_admitted,
    "patient_days": patient_days,
    "ventilator_days": ventilator_days,
    "catheter_days": catheter_days,
    "central_line_days": central_line_days,
    "vap_rate": vap_rate,
    "cauti_rate": cauti_rate,
    "bsi_rate": bsi_rate,
    "ssi_rate": ssi_rate,
    "hand_hygiene_compliance": hand_hygiene_compliance,
    "consent_coverage_inpatient": consent_coverage_inpatient,
    "consents_recorded": consents_recorded,
    "consent_refusals": consent_refusals,
    "patient_satisfaction": patient_satisfaction,
    "complaints_received": complaints_received,
    "complaints_resolved": complaints_resolved,
    "complaint_resolution_rate": complaint_resolution_rate,
    "patient_falls": patient_falls,
    "pressure_ulcers": pressure_ulcers,
    "medication_errors": medication_errors,
    "sentinel_events": sentinel_events,
    "wrong_patient_events": wrong_patient_events,
    "look_alike_sound_alike": look_alike_sound_alike,
    "needle_stick_injuries": needle_stick_injuries,
    "staff_injury_reports": staff_injury_reports,
    "prescriptions_per_visit": prescriptions_per_visit,
    "adverse_events_reported": adverse_events_reported,
    "certificates_issued": certificates_issued,
    "reason_recorded": reason_recorded,
    "average_length_of_stay": average_length_of_stay,
    "readmissions_30d": readmissions_30d,
    "inpatient_mortality": inpatient_mortality,
    "discharge_against_advice": discharge_against_advice,
    "investigations_completed": investigations_completed,
    "theatre_cases": theatre_cases,
    "theatre_utilisation": theatre_utilisation,
    "theatre_cancellations": theatre_cancellations,
    "theatre_cancellation_rate": theatre_cancellation_rate,
    "return_to_theatre": return_to_theatre,
    "return_to_theatre_rate": return_to_theatre_rate,
}


async def compute(db: AsyncSession, code: str, start: datetime, end: datetime) -> dict:
    """One indicator's value for a period, with its definition attached."""

    indicator = BY_CODE[code]
    parts = None
    if code in INFECTION_PARTS:
        # One read supplies the rate and the two halves it divides, so a report can
        # never print a quotient beside a denominator from a different moment.
        parts = await INFECTION_PARTS[code](db, start, end)
        value = _rate_from_parts(parts)
    else:
        value = await COMPUTERS[code](db, start, end)
    report = {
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
    if parts is not None:
        report["parts"] = parts
    return report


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
        # `compute()` and not `COMPUTERS[...]`: a trend point is a quotient too, and
        # `SeriesPoint.parts` has always promised the cases and the exposure beside it
        # while this loop sent `None` for every month. One read per month supplies
        # both, so a point cannot pair a rate with a denominator from another moment.
        report = await compute(db, code, start, finish)
        point = {
            "start": start.date().isoformat(),
            "end": finish.date().isoformat(),
            "value": report["value"],
            "available": report["available"],
        }
        if report.get("parts") is not None:
            point["parts"] = report["parts"]
        points.append(point)
    return points


async def compute_all(db: AsyncSession, start: datetime, end: datetime) -> list[dict]:
    return [await compute(db, indicator.code, start, end) for indicator in INDICATORS]


__all__ = [
    "COMPUTERS",
    "bed_days",
    "compute",
    "compute_all",
    "month_periods",
    "patient_days",
    "ventilator_days",
    "catheter_days",
    "central_line_days",
    "device_days_from_census",
    "device_associated_rate",
    "count_infection_cases",
    "INFECTION_PARTS",
    "consent_coverage",
    "consent_coverage_inpatient",
    "consents_recorded",
    "consent_refusals",
    "count_consents",
    "satisfaction_mean",
    "count_feedback",
    "count_resolutions",
    "resolution_rate",
    "patient_satisfaction",
    "complaints_received",
    "complaints_resolved",
    "complaint_resolution_rate",
    "THEATRE_RETURN_WINDOW_DAYS",
    "theatre_minutes",
    "utilisation_rate",
    "cancellation_rate",
    "count_returns",
    "theatre_cases",
    "theatre_utilisation",
    "theatre_cancellations",
    "theatre_cancellation_rate",
    "return_to_theatre",
    "return_to_theatre_rate",
    "count_incidents",
    "incident_rate",
    "patient_falls",
    "pressure_ulcers",
    "medication_errors",
    "sentinel_events",
    "wrong_patient_events",
    "look_alike_sound_alike",
    "needle_stick_injuries",
    "staff_injury_reports",
    "INFECTION_RATES",
    "SSI_SITE",
    "SSI_PER_PROCEDURES",
    "vap_rate",
    "cauti_rate",
    "bsi_rate",
    "procedure_associated_rate",
    "ssi_rate",
    "series",
]
