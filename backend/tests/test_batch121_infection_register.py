"""Gate tests for batch B121: the infection surveillance register.

B119 supplied the bed-day denominator and B120 the device-day one. Every PSQ.3
infection rate was still uncomputable because there was nothing to put in the
numerator. `InfectionEvent` is that numerator: one row per diagnosed infection, with
its site, the organism grown and the onset date.

The rules this batch exists to hold:

* **A rate with no denominator is ``None``, not ``0.0``.** A census that was never kept
  and a ward with no infection must not print the same number.
* **Zero exposure is ``None`` too.** ``0.0`` per 1,000 device-days over zero device-days
  reads as a perfect ward; it is an empty one. A case recorded against zero exposure is
  a data problem, not a rate.
* **A real zero is ``0.0``.** No cases over an exposure that exists is the number a
  hospital wants to see, and it must not be suppressed.
* **A count of recorded cases cannot prove the register was kept.** So the case count
  and the exposure are reported separately, and the rate's availability comes from the
  denominator.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

MONTH_START = datetime(2026, 11, 1, tzinfo=UTC)
MONTH_END = datetime(2026, 12, 1, tzinfo=UTC)


def _days(count: float) -> datetime:
    return MONTH_START + timedelta(days=count)


# ------------------------------------------------------------------ the rate itself
def test_a_rate_is_cases_per_thousand_device_days() -> None:
    from app.services.indicators import device_associated_rate

    assert device_associated_rate(2, 500.0) == 4.0


def test_a_rate_is_rounded_to_two_places() -> None:
    from app.services.indicators import device_associated_rate

    # 1 case in 300 device-days is 3.3333... per 1,000.
    assert device_associated_rate(1, 300.0) == 3.33


def test_no_census_is_none_and_not_a_zero_rate() -> None:
    """The whole point: an unmeasured ward is not a clean one."""

    from app.services.indicators import device_associated_rate

    assert device_associated_rate(0, None) is None
    assert device_associated_rate(3, None) is None


def test_zero_exposure_is_none_even_when_cases_were_recorded() -> None:
    from app.services.indicators import device_associated_rate

    assert device_associated_rate(2, 0.0) is None


def test_zero_exposure_with_no_cases_is_none_and_not_zero() -> None:
    """0/0 is undefined. Printing 0.0 says the ward was perfect, not empty."""

    from app.services.indicators import device_associated_rate

    assert device_associated_rate(0, 0.0) is None


def test_no_cases_over_a_real_exposure_is_a_real_zero() -> None:
    from app.services.indicators import device_associated_rate

    assert device_associated_rate(0, 400.0) == 0.0


# ------------------------------------------------------------------ the numerator
def test_cases_are_counted_for_their_own_site_only() -> None:
    from app.services.indicators import count_infection_cases

    events = [
        (_days(2), "vap"),
        (_days(3), "cauti"),
        (_days(4), "vap"),
    ]
    assert count_infection_cases(events, "vap", MONTH_START, MONTH_END) == 2
    assert count_infection_cases(events, "cauti", MONTH_START, MONTH_END) == 1
    assert count_infection_cases(events, "bsi", MONTH_START, MONTH_END) == 0


def test_a_case_outside_the_period_is_not_counted() -> None:
    from app.services.indicators import count_infection_cases

    events = [
        (MONTH_START - timedelta(days=1), "vap"),   # October: not this month
        (_days(5), "vap"),
        (MONTH_END, "vap"),                          # 1 December: next month's onset
    ]
    assert count_infection_cases(events, "vap", MONTH_START, MONTH_END) == 1


def test_the_period_is_half_open_at_both_ends() -> None:
    """The first day counts and the last day does not - the B119/B120 convention."""

    from app.services.indicators import count_infection_cases

    events = [(MONTH_START, "bsi"), (MONTH_END, "bsi")]
    assert count_infection_cases(events, "bsi", MONTH_START, MONTH_END) == 1


def test_an_inverted_period_counts_nothing() -> None:
    from app.services.indicators import count_infection_cases

    events = [(_days(5), "vap")]
    assert count_infection_cases(events, "vap", MONTH_END, MONTH_START) == 0


def test_a_naive_stored_onset_date_does_not_raise() -> None:
    """SQLite hands back naive datetimes for an aware column (the B119 trap)."""

    from app.services.indicators import count_infection_cases

    naive = datetime(2026, 11, 7)
    assert count_infection_cases([(naive, "vap")], "vap", MONTH_START, MONTH_END) == 1


# ------------------------------------------------------------------ the catalogue
def test_the_three_device_rates_are_declared_with_their_own_denominators() -> None:
    from app.core.indicators import BY_CODE

    for code, word in (
        ("vap_rate", "ventilator"),
        ("cauti_rate", "catheter"),
        ("bsi_rate", "central line"),
    ):
        indicator = BY_CODE[code]
        assert indicator.unit == "per_1000_device_days"
        assert indicator.group == "safety"
        assert indicator.standard == "NABH PSQ.3"
        assert word in indicator.denominator.lower()
        # A numerator nobody can read is a number nobody can check.
        assert indicator.numerator


def test_every_rate_site_has_a_device_day_indicator_behind_it() -> None:
    from app.services.indicators import COMPUTERS, INFECTION_RATES

    assert sorted(INFECTION_RATES) == ["bsi", "cauti", "vap"]
    for code in INFECTION_RATES.values():
        assert code in COMPUTERS


def test_the_coverage_report_now_serves_the_infection_family() -> None:
    from app.core.psq3 import coverage

    infection = next(
        family for family in coverage()["families"] if family["code"] == "infection"
    )
    # B121 put three of the five indicators behind a register; B122 added the hand
    # hygiene audit as the fourth, and B127 the `ssi` site as the fifth - so the family
    # is whole now and says so instead of naming a gap. This asserts what B121 is
    # responsible for (its three rates are served) and that the register it added is
    # no longer described as missing.
    for code in ("vap_rate", "cauti_rate", "bsi_rate"):
        assert code in infection["served_by"]
    assert "no table records" not in (infection["missing_data"] or "")
    # The excuse that the register did not exist is gone, on every path.
    assert "nothing to put in the numerator" not in (infection["missing_data"] or "")
    # The family is complete since B127, and a complete family names no gap.
    assert infection["data_held"] is True
    assert infection["missing_data"] is None


# ------------------------------------------------------------------ the register table
def test_the_register_records_site_organism_and_onset() -> None:
    from app.models.infection_event import InfectionEvent

    columns = InfectionEvent.__table__.columns
    for name in ("admission_id", "site", "organism", "onset_date", "recorded_by"):
        assert name in columns
    # An unknown organism is NULL, not the string "none grown".
    assert columns["organism"].nullable is True
    for name in ("admission_id", "site", "onset_date", "recorded_by"):
        assert columns[name].nullable is False


def test_one_site_cannot_begin_twice_on_one_day_for_one_admission() -> None:
    from app.models.infection_event import InfectionEvent

    unique = [
        constraint
        for constraint in InfectionEvent.__table__.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    ]
    keys = [sorted(column.name for column in constraint.columns) for constraint in unique]
    assert ["admission_id", "onset_date", "site"] in keys


def test_the_site_codes_are_the_ones_the_rates_select() -> None:
    from app.models.infection_event import INFECTION_SITE_DEVICES
    from app.services.indicators import INFECTION_RATES

    # Every device-associated rate has a site that can be recorded against it.
    assert set(INFECTION_RATES) <= set(INFECTION_SITE_DEVICES)
    # B127 added the one site that is NOT device-associated: a surgical site infection
    # divides by procedures, so it is recorded here and rated by `ssi_rate`, never by a
    # device-day column.
    assert "ssi" in INFECTION_SITE_DEVICES
    assert INFECTION_SITE_DEVICES["ssi"] is None
    assert "ssi" not in INFECTION_RATES


def test_the_migration_builds_on_the_device_census() -> None:
    from pathlib import Path
    import runpy

    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0047_infection_register.py"
    )
    namespace = runpy.run_path(str(path))
    assert namespace["revision"] == "0047_infection_register"
    assert namespace["down_revision"] == "0046_device_day_census"


# ------------------------------------------------------------------ against a database
async def _seed(session):
    """Two admissions, a census, and a register with three cases and one no-growth."""

    from app.models.admission import Admission
    from app.models.bed import Bed
    from app.models.device_day import DeviceDay
    from app.models.infection_event import InfectionEvent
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

    # Two ventilator days, two catheter days, one central-line day in November.
    census = [
        (admissions[0], _days(1), True, False, True),
        (admissions[0], _days(2), True, True, False),
        (admissions[1], _days(3), False, True, False),
        (admissions[1], MONTH_END + timedelta(days=1), True, True, True),  # December
    ]
    for admission, day, vent, cath, line in census:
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

    # One VAP, one CAUTI, one BSI - and one October VAP that is not this month's.
    register = [
        (admissions[0], "vap", "Pseudomonas aeruginosa", _days(2)),
        (admissions[1], "cauti", "Escherichia coli", _days(4)),
        (admissions[0], "bsi", None, _days(5)),
        (admissions[1], "vap", "Acinetobacter", MONTH_START - timedelta(days=3)),
    ]
    for admission, site, organism, day in register:
        session.add(
            InfectionEvent(
                admission_id=admission.id,
                site=site,
                organism=organism,
                onset_date=day,
                recorded_by=user.id,
                created_at=day,
                updated_at=day,
            )
        )
    await session.commit()


def _rates():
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
                await indicators.vap_rate(session, MONTH_START, MONTH_END),
                await indicators.cauti_rate(session, MONTH_START, MONTH_END),
                await indicators.bsi_rate(session, MONTH_START, MONTH_END),
            )
        await engine.dispose()
        return values

    return asyncio.run(scenario())


def test_the_service_divides_the_register_by_the_census() -> None:
    # VAP: 1 November case (the October one is not this month) over 2 ventilator-days
    # = 500.0 per 1,000. CAUTI: 1 case over 2 catheter-days = 500.0. BSI: 1 case over
    # 1 central-line day = 1000.0. The December census row belongs to no rate here.
    assert _rates() == (500.0, 500.0, 1000.0)


def test_a_census_kept_with_no_device_gives_no_rate() -> None:
    """Rows exist, all say "no device": 0 device-days, so 0/0 is None, not 0.0."""

    from app.services import indicators

    async def scenario():
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from app.db.base import Base
        import app.models  # noqa: F401

        from app.models.admission import Admission
        from app.models.bed import Bed
        from app.models.device_day import DeviceDay
        from app.models.patient import Patient
        from app.models.user import User

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            now = datetime(2026, 11, 1, tzinfo=UTC)
            patient = Patient(patient_number="P-009", first_name="Chand", last_name="Iyer",
                              gender="male", created_at=now, updated_at=now)
            bed = Bed(bed_number="B-9", occupancy_status="occupied",
                      created_at=now, updated_at=now)
            user = User(username="qa-nurse-2", password_hash="x", full_name="QA Nurse",
                        created_at=now, updated_at=now)
            session.add_all([patient, bed, user])
            await session.flush()
            admission = Admission(
                patient_id=patient.id, admission_number="A-009",
                admission_datetime=_days(1), bed_id=bed.id, admitted_by=user.id,
                admission_status="admitted", admission_year=2026,
                created_at=_days(1), updated_at=_days(1),
            )
            session.add(admission)
            await session.flush()
            session.add(
                DeviceDay(admission_id=admission.id, census_date=_days(2),
                          ventilator=False, urinary_catheter=False, central_line=False,
                          recorded_by=user.id, created_at=_days(2), updated_at=_days(2))
            )
            await session.commit()
            value = await indicators.vap_rate(session, MONTH_START, MONTH_END)
        await engine.dispose()
        return value

    assert asyncio.run(scenario()) is None


def test_an_empty_hospital_reports_the_rate_as_unavailable_with_its_definition() -> None:
    from tests._qa_harness import auth_headers, make_client

    with make_client() as client:
        rows = client.get("/api/v1/indicators", headers=auth_headers()).json()

    for code, word in (
        ("vap_rate", "ventilator"),
        ("cauti_rate", "catheter"),
        ("bsi_rate", "central line"),
    ):
        row = next(item for item in rows if item["code"] == code)
        assert row["unit"] == "per_1000_device_days"
        assert row["group"] == "safety"
        assert row["numerator"] and row["denominator"]
        assert word in row["denominator"].lower()
        # An empty hospital has no census, so the rate is absent, not zero.
        assert row["value"] is None
        assert row["available"] is False
