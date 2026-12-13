"""Gate tests for batch B119: inpatient bed-days, the PSQ.3 denominator.

The coverage report had said for two batches that the patient-safety and infection
families were missing "a register and denominators". The register is PSQ.1 work. The
denominator is arithmetic on records the hospital already keeps: every admission has
a start, every discharge has an end.

Three rules are held here, and each is the kind of thing a dashboard gets wrong:

* A stay that straddles the period boundary contributes only the part inside it -
  otherwise March and April both report the whole stay and the rates silently halve.
* A stay that has not ended has not stopped occupying a bed, so it runs to the end of
  the period. Otherwise the current month would report zero patient-days until the
  month closed, and every rate in it would be undefined.
* A rate divides by this figure, so an empty period is ``0.0`` and no rate, while an
  inverted period is ``None`` - there is no window to measure at all.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

MONTH_START = datetime(2026, 11, 1, tzinfo=UTC)
MONTH_END = datetime(2026, 12, 1, tzinfo=UTC)


def _days(count: float) -> datetime:
    return MONTH_START + timedelta(days=count)


# ------------------------------------------------------------------ arithmetic
def test_a_stay_entirely_inside_the_period_counts_in_full() -> None:
    from app.services.indicators import bed_days

    assert bed_days([(_days(2), _days(6))], MONTH_START, MONTH_END) == 4.0


def test_a_stay_straddling_the_start_counts_only_the_part_inside() -> None:
    """March must not claim a stay that began in February, nor April all of it."""

    from app.services.indicators import bed_days

    assert bed_days([(MONTH_START - timedelta(days=10), _days(5))], MONTH_START, MONTH_END) == 5.0


def test_a_stay_straddling_the_end_counts_only_the_part_inside() -> None:
    from app.services.indicators import bed_days

    # 29 November to 1 December is two days inside the month.
    assert bed_days([(_days(28), MONTH_END + timedelta(days=7))], MONTH_START, MONTH_END) == 2.0


def test_an_open_stay_runs_to_the_end_of_the_period() -> None:
    """The current month is measurable while it is still happening."""

    from app.services.indicators import bed_days

    assert bed_days([(_days(25), None)], MONTH_START, MONTH_END) == 5.0


def test_a_stay_that_ended_before_the_period_contributes_nothing() -> None:
    from app.services.indicators import bed_days

    assert (
        bed_days([(MONTH_START - timedelta(days=9), MONTH_START - timedelta(days=3))], MONTH_START, MONTH_END)
        == 0.0
    )


def test_stays_are_summed_across_patients() -> None:
    from app.services.indicators import bed_days

    episodes = [(_days(1), _days(3)), (_days(4), _days(9)), (_days(20), None)]
    assert bed_days(episodes, MONTH_START, MONTH_END) == 2.0 + 5.0 + 10.0


def test_an_empty_month_is_zero_and_an_inverted_period_is_none() -> None:
    """No beds occupied and no window to measure are different statements."""

    from app.services.indicators import bed_days

    assert bed_days([], MONTH_START, MONTH_END) == 0.0
    assert bed_days([(_days(1), _days(2))], MONTH_START, MONTH_START) is None
    assert bed_days([(_days(1), _days(2))], MONTH_END, MONTH_START) is None


def test_a_naive_stored_timestamp_does_not_raise() -> None:
    """SQLite returns naive datetimes for aware columns; comparing them raises."""

    from app.services.indicators import bed_days

    naive_start = datetime(2026, 11, 2)
    naive_end = datetime(2026, 11, 5)
    assert bed_days([(naive_start, naive_end)], MONTH_START, MONTH_END) == 3.0
    assert bed_days([(_days(2), _days(5))], datetime(2026, 11, 1), datetime(2026, 12, 1)) == 3.0


def test_half_days_are_kept_and_rounded_to_two_places() -> None:
    """A twelve-hour stay is half a bed-day, not zero and not one."""

    from app.services.indicators import bed_days

    assert bed_days([(_days(1), _days(1) + timedelta(hours=12))], MONTH_START, MONTH_END) == 0.5
    assert bed_days([(_days(1), _days(1) + timedelta(hours=8))], MONTH_START, MONTH_END) == 0.33


# ------------------------------------------------------------------ the catalogue
def test_the_indicator_is_declared_with_a_denominator_a_clinician_can_check() -> None:
    from app.core.indicators import BY_CODE

    indicator = BY_CODE["patient_days"]
    assert indicator.unit == "days"
    assert indicator.group == "inpatient"
    assert indicator.standard == "NABH PSQ.3"
    assert "bed" in indicator.numerator.lower()


def test_every_declared_indicator_still_has_a_computer() -> None:
    from app.core.indicators import INDICATORS
    from app.services.indicators import COMPUTERS

    assert {indicator.code for indicator in INDICATORS} == set(COMPUTERS)


def test_the_coverage_report_no_longer_calls_the_denominator_missing() -> None:
    from app.core.psq3 import PSQ3_FAMILIES

    families = {family.code: family for family in PSQ3_FAMILIES}
    # The infection family named the denominator as missing when this batch was written;
    # B126 supplied the procedures and B127 the `ssi` site, so the family now holds its
    # data and names no gap at all.
    assert families["infection"].missing_data is None
    # B123 supplied the register patient safety was waiting for, so the family no
    # longer names a gap at all - and the bed-day denominator this batch added is
    # what its falls and pressure-ulcer rates divide by.
    assert families["patient_safety"].data_held is True
    assert families["patient_safety"].missing_data is None
    assert "patient_falls" in families["patient_safety"].served_by
    # The infection family was short of surgical site infection when this batch was
    # written; B127 closed it, so the family now holds its data. What B119 is
    # responsible for is the bed-day denominator, asserted above.
    assert families["infection"].data_held is True


# ------------------------------------------------------------------ against a database
async def _seed(session, rows):
    """Insert patients, a bed, a user and the admissions the case describes."""

    from app.models.admission import Admission
    from app.models.bed import Bed
    from app.models.discharge import Discharge
    from app.models.patient import Patient
    from app.models.user import User

    now = datetime(2026, 11, 1, tzinfo=UTC)
    patient = Patient(
        patient_number="P-001",
        first_name="Asha",
        last_name="Rao",
        gender="female",
        created_at=now,
        updated_at=now,
    )
    bed = Bed(bed_number="B-1", occupancy_status="occupied", created_at=now, updated_at=now)
    user = User(
        username="qa-nurse",
        password_hash="x",
        full_name="QA Nurse",
        created_at=now,
        updated_at=now,
    )
    session.add_all([patient, bed, user])
    await session.flush()

    for index, (admitted, status, discharged_at, discharge_status) in enumerate(rows, start=1):
        admission = Admission(
            patient_id=patient.id,
            admission_number=f"A-{index:03d}",
            admission_datetime=admitted,
            bed_id=bed.id,
            admitted_by=user.id,
            admission_status=status,
            admission_year=2026,
            created_at=admitted,
            updated_at=admitted,
        )
        session.add(admission)
        await session.flush()
        if discharged_at is not None:
            session.add(
                Discharge(
                    admission_id=admission.id,
                    discharge_number=f"D-{index:03d}",
                    discharge_datetime=discharged_at,
                    discharge_status=discharge_status,
                    discharged_by=user.id,
                    created_at=discharged_at,
                    updated_at=discharged_at,
                )
            )
    await session.commit()


def test_the_service_reads_admissions_and_discharges_from_the_database() -> None:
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
            await _seed(
                session,
                [
                    (_days(2), "admitted", _days(6), "discharged"),      # 4 days
                    (_days(25), "admitted", None, None),                 # open: 5 days
                    (MONTH_START - timedelta(days=20), "discharged",
                     MONTH_START - timedelta(days=2), "discharged"),     # before: 0
                    (_days(3), "cancelled", _days(4), "discharged"),     # never a bed
                ],
            )
            value = await indicators.patient_days(session, MONTH_START, MONTH_END)
        await engine.dispose()
        return value

    assert asyncio.run(scenario()) == 9.0


def test_a_cancelled_discharge_record_does_not_end_the_stay() -> None:
    """The patient did not leave when a cancelled row says they did."""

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
            await _seed(session, [(_days(26), "admitted", _days(27), "cancelled")])
            value = await indicators.patient_days(session, MONTH_START, MONTH_END)
        await engine.dispose()
        return value

    # 27 Nov -> 1 Dec is 4 days; ending it at the cancelled 28 Nov would be 1.
    assert asyncio.run(scenario()) == 4.0


def test_the_endpoint_serves_it_with_its_definition() -> None:
    from tests._qa_harness import auth_headers, make_client

    with make_client() as client:
        rows = client.get("/api/v1/indicators", headers=auth_headers()).json()

    row = next(item for item in rows if item["code"] == "patient_days")
    assert row["unit"] == "days"
    assert row["group"] == "inpatient"
    assert row["numerator"] and row["denominator"]
    # An empty hospital has no bed-days, and says so as a number, not as a gap.
    assert row["value"] == 0.0
    assert row["available"] is True
