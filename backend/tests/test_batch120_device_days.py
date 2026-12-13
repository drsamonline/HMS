"""Gate tests for batch B120: the device-day census, the infection denominators.

VAP, CAUTI and bloodstream-infection rates are per 1,000 device-days. `patient_days`
(B119) supplied the bed-day denominator; this supplies the device one, from a table
that records a device **per day** rather than per event.

The rule this batch exists to hold is the one `docs/NABH-PSQ3.md` calls "the zero that
is not a zero":

* **No census rows in the period is ``None``, not ``0``.** A ward where nobody was on a
  ventilator and a ward where nobody counted both print zero if you let them, and only
  one of those is a fact.
* **Rows that all say "no device" is ``0.0``.** The census was kept and the patient was
  on nothing - that is a real zero, and a rate over it is meaningful.
* A census row dated outside the period is not counted, and an inverted period has no
  window to measure, so it is ``None``.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

MONTH_START = datetime(2026, 11, 1, tzinfo=UTC)
MONTH_END = datetime(2026, 12, 1, tzinfo=UTC)


def _days(count: float) -> datetime:
    return MONTH_START + timedelta(days=count)


# ------------------------------------------------------------------ arithmetic
def test_a_day_on_the_device_counts_once() -> None:
    from app.services.indicators import device_days_from_census

    entries = [(_days(3), True), (_days(4), True)]
    assert device_days_from_census(entries, MONTH_START, MONTH_END) == 2.0


def test_a_day_not_on_the_device_is_counted_as_off_and_not_as_missing() -> None:
    from app.services.indicators import device_days_from_census

    entries = [(_days(3), True), (_days(4), False), (_days(5), False)]
    assert device_days_from_census(entries, MONTH_START, MONTH_END) == 1.0


def test_no_census_rows_is_none_and_not_zero() -> None:
    """The whole point: an unkept census is unknown, not zero-risk."""

    from app.services.indicators import device_days_from_census

    assert device_days_from_census([], MONTH_START, MONTH_END) is None


def test_a_census_kept_with_no_device_in_use_is_a_real_zero() -> None:
    from app.services.indicators import device_days_from_census

    entries = [(_days(3), False), (_days(4), False)]
    assert device_days_from_census(entries, MONTH_START, MONTH_END) == 0.0


def test_rows_outside_the_period_are_not_counted() -> None:
    from app.services.indicators import device_days_from_census

    entries = [
        (MONTH_START - timedelta(days=3), True),   # October: not this month
        (_days(2), True),
        (MONTH_END, True),                          # 1 December: the next month's day
    ]
    assert device_days_from_census(entries, MONTH_START, MONTH_END) == 1.0


def test_a_period_with_only_outside_rows_is_none_not_zero() -> None:
    """No row *in the window* is the same statement as no rows at all."""

    from app.services.indicators import device_days_from_census

    assert device_days_from_census([(MONTH_END + timedelta(days=2), True)], MONTH_START, MONTH_END) is None


def test_an_inverted_period_is_none() -> None:
    from app.services.indicators import device_days_from_census

    assert device_days_from_census([(_days(3), True)], MONTH_END, MONTH_START) is None


def test_a_naive_stored_census_date_does_not_raise() -> None:
    """SQLite hands back naive datetimes for an aware column (the B119 trap)."""

    from app.services.indicators import device_days_from_census

    naive = datetime(2026, 11, 5)
    assert device_days_from_census([(naive, True)], MONTH_START, MONTH_END) == 1.0


def test_days_are_summed_across_patients() -> None:
    from app.services.indicators import device_days_from_census

    entries = [(_days(1), True), (_days(1), True), (_days(2), True), (_days(2), False)]
    assert device_days_from_census(entries, MONTH_START, MONTH_END) == 3.0


# ------------------------------------------------------------------ the catalogue
def test_the_three_device_indicators_are_declared_with_their_own_numerators() -> None:
    from app.core.indicators import BY_CODE

    for code, word in (
        ("ventilator_days", "ventilator"),
        ("catheter_days", "catheter"),
        ("central_line_days", "central line"),
    ):
        indicator = BY_CODE[code]
        assert indicator.unit == "days"
        assert indicator.group == "inpatient"
        assert indicator.standard == "NABH PSQ.3"
        assert word in indicator.numerator.lower()
        # A denominator nobody can read is a number nobody can check.
        assert indicator.denominator


def test_every_declared_indicator_still_has_a_computer() -> None:
    from app.core.indicators import INDICATORS
    from app.services.indicators import COMPUTERS

    assert sorted(COMPUTERS) == sorted(indicator.code for indicator in INDICATORS)


def test_the_coverage_report_no_longer_calls_the_device_denominator_missing() -> None:
    from app.core.psq3 import coverage

    infection = next(
        family for family in coverage()["families"] if family["code"] == "infection"
    )
    # The denominator was missing when this batch was written; B121 added the register
    # and B127 the `ssi` site, so the family now holds its data and names no gap at
    # all. What B120 is responsible for is the device-day half: the three device-day
    # indicators are served, and they are what the three device-associated rates divide
    # by - asserted here rather than in the family's prose, which no longer has any.
    assert infection["data_held"] is True
    assert infection["missing_data"] is None
    from app.services.indicators import COMPUTERS

    for code in ("ventilator_days", "catheter_days", "central_line_days"):
        assert code in COMPUTERS


# ------------------------------------------------------------------ against a database
async def _seed(session):
    """Two patients, a bed, a user, and five census rows across three days."""

    from app.models.admission import Admission
    from app.models.bed import Bed
    from app.models.device_day import DeviceDay
    from app.models.patient import Patient
    from app.models.user import User

    now = datetime(2026, 11, 1, tzinfo=UTC)
    patients = [
        Patient(patient_number="P-001", first_name="Asha", last_name="Rao",
                gender="female", created_at=now, updated_at=now),
        Patient(patient_number="P-002", first_name="Bilal", last_name="Khan",
                gender="male", created_at=now, updated_at=now),
    ]
    bed = Bed(bed_number="B-1", occupancy_status="occupied", created_at=now, updated_at=now)
    user = User(username="qa-nurse", password_hash="x", full_name="QA Nurse",
                created_at=now, updated_at=now)
    session.add_all([*patients, bed, user])
    await session.flush()

    admissions = []
    for index, patient in enumerate(patients, start=1):
        admission = Admission(
            patient_id=patient.id,
            admission_number=f"A-{index:03d}",
            admission_datetime=_days(1),
            bed_id=bed.id,
            admitted_by=user.id,
            admission_status="admitted",
            admission_year=2026,
            created_at=_days(1),
            updated_at=_days(1),
        )
        session.add(admission)
        await session.flush()
        admissions.append(admission)

    rows = [
        # patient 1: two ventilator days, one of them also a central line
        (admissions[0], _days(1), True, False, True),
        (admissions[0], _days(2), True, True, False),
        # patient 2: a census day with nothing in use
        (admissions[1], _days(1), False, False, False),
        # patient 2: a catheter day
        (admissions[1], _days(3), False, True, False),
        # outside the month entirely
        (admissions[1], MONTH_END + timedelta(days=2), True, True, True),
    ]
    for admission, day, vent, cath, line in rows:
        session.add(
            DeviceDay(
                admission_id=admission.id,
                census_date=day,
                ventilator=vent,
                urinary_catheter=cath,
                central_line=line,
                recorded_by=user.id,
                created_at=day,
                updated_at=day,
            )
        )
    await session.commit()


def test_the_service_reads_the_census_from_the_database() -> None:
    from app.services import indicators

    async def scenario():
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from app.db.base import Base
        import app.models  # noqa: F401

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            await _seed(session)
            values = (
                await indicators.ventilator_days(session, MONTH_START, MONTH_END),
                await indicators.catheter_days(session, MONTH_START, MONTH_END),
                await indicators.central_line_days(session, MONTH_START, MONTH_END),
            )
        await engine.dispose()
        return values

    # Ventilator: patient 1 on days 1 and 2. Catheter: patient 1 on day 2 and
    # patient 2 on day 3. Central line: patient 1 on day 1. The December row is on a
    # ventilator, a catheter and a line, and is none of these - it is next month's day.
    assert asyncio.run(scenario()) == (2.0, 2.0, 1.0)


def test_an_empty_census_is_none_and_not_a_zero_rate() -> None:
    from app.services import indicators

    async def scenario():
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from app.db.base import Base
        import app.models  # noqa: F401

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            value = await indicators.ventilator_days(session, MONTH_START, MONTH_END)
        await engine.dispose()
        return value

    assert asyncio.run(scenario()) is None


def test_the_endpoint_serves_it_as_unavailable_with_its_definition() -> None:
    from tests._qa_harness import auth_headers, make_client

    with make_client() as client:
        rows = client.get("/api/v1/indicators", headers=auth_headers()).json()

    row = next(item for item in rows if item["code"] == "ventilator_days")
    assert row["unit"] == "days"
    assert row["group"] == "inpatient"
    assert row["numerator"] and row["denominator"]
    # An empty hospital has no census, so the number is absent, not zero.
    assert row["value"] is None
    assert row["available"] is False
