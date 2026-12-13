"""Gate tests for batch B123: the safety incident register, and three families it unlocks.

`docs/NABH-PSQ3.md` ranks what would move each PSQ.3 family, cheapest first. Its second
item was "one table with patient or staff, category, severity, review and closure", and
it is the one table that unlocks three families at once: patient safety, the rest of
medication safety, and staff safety.

The rules this batch exists to hold:

* **A rate with no bed-days is ``None``, not ``0.0``.** A hospital that recorded no
  inpatient day is not a hospital with no falls.
* **A real zero is ``0.0``.** No incident over a denominator that exists is the number
  the register exists to make visible.
* **A category that is not an opinion is pinned to its person kind.** A needle-stick is
  a staff injury; a fall is a patient incident. The database refuses the other.
* **A staff incident carries no admission**, so a staff injury is never divided by
  patient bed-days.
* **Closed means closed on a date, and a date means closed.** An open review with a
  closing date would let "days to closure" be computed for a review that has not
  finished.
* **A report cannot precede the incident it reports.**
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

MONTH_START = datetime(2026, 11, 1, tzinfo=UTC)
MONTH_END = datetime(2026, 12, 1, tzinfo=UTC)


def _day(offset: float) -> datetime:
    return MONTH_START + timedelta(days=offset)


# ------------------------------------------------------------------ the count itself
def _row(offset: float, category: str, severity: str, person_kind: str):
    return (_day(offset), category, severity, person_kind)


def test_a_count_with_no_filter_counts_every_incident_in_the_period() -> None:
    from app.services.indicators import count_incidents

    rows = [
        _row(2, "fall", "minor", "patient"),
        _row(3, "needle_stick", "moderate", "staff"),
        _row(40, "fall", "minor", "patient"),
    ]
    assert count_incidents(rows, MONTH_START, MONTH_END) == 2


def test_the_category_filter_counts_one_category_only() -> None:
    from app.services.indicators import count_incidents

    rows = [
        _row(2, "fall", "minor", "patient"),
        _row(4, "fall", "severe", "patient"),
        _row(5, "pressure_ulcer", "moderate", "patient"),
    ]
    assert count_incidents(rows, MONTH_START, MONTH_END, category="fall") == 2
    assert (
        count_incidents(rows, MONTH_START, MONTH_END, category="pressure_ulcer") == 1
    )
    assert count_incidents(rows, MONTH_START, MONTH_END, category="wrong_patient") == 0


def test_the_severity_filter_counts_sentinel_events_across_person_kinds() -> None:
    from app.services.indicators import count_incidents

    rows = [
        _row(2, "fall", "sentinel", "patient"),
        _row(3, "other", "sentinel", "staff"),
        _row(4, "fall", "severe", "patient"),
    ]
    assert count_incidents(rows, MONTH_START, MONTH_END, severity="sentinel") == 2


def test_the_person_kind_filter_separates_staff_from_patients() -> None:
    from app.services.indicators import count_incidents

    rows = [
        _row(2, "needle_stick", "minor", "staff"),
        _row(3, "other", "minor", "staff"),
        _row(4, "fall", "minor", "patient"),
        _row(5, "other", "minor", "visitor"),
    ]
    assert count_incidents(rows, MONTH_START, MONTH_END, person_kind="staff") == 2
    assert count_incidents(rows, MONTH_START, MONTH_END, person_kind="patient") == 1


def test_the_filters_combine_rather_than_replace_each_other() -> None:
    from app.services.indicators import count_incidents

    rows = [
        _row(2, "needle_stick", "sentinel", "staff"),
        _row(3, "needle_stick", "minor", "staff"),
        _row(4, "needle_stick", "sentinel", "patient"),  # not possible in the table,
        #                                                    but the filter must still
        #                                                    be an AND, not a menu
    ]
    assert (
        count_incidents(
            rows, MONTH_START, MONTH_END, category="needle_stick", severity="sentinel"
        )
        == 2
    )
    assert (
        count_incidents(
            rows,
            MONTH_START,
            MONTH_END,
            category="needle_stick",
            severity="sentinel",
            person_kind="staff",
        )
        == 1
    )


def test_the_period_is_half_open() -> None:
    from app.services.indicators import count_incidents

    # November has 30 days: _day(29) is 30 November, _day(30) is 1 December.
    rows = [_row(29, "fall", "minor", "patient"), _row(30, "fall", "minor", "patient")]
    assert count_incidents(rows, MONTH_START, MONTH_END) == 1


def test_an_inverted_period_counts_nothing() -> None:
    from app.services.indicators import count_incidents

    assert count_incidents([_row(2, "fall", "minor", "patient")], MONTH_END, MONTH_START) == 0


# ------------------------------------------------------------------ the rate itself
def test_the_rate_is_cases_over_bed_days_per_thousand() -> None:
    from app.services.indicators import incident_rate

    # 2 falls over 40 bed-days = 50.0 per 1,000.
    assert incident_rate(2, 40.0) == 50.0


def test_the_rate_is_rounded_to_two_places() -> None:
    from app.services.indicators import incident_rate

    # 1 over 3 bed-days = 333.333...
    assert incident_rate(1, 3.0) == 333.33


def test_no_bed_days_is_none_and_not_a_zero() -> None:
    """The whole point: a hospital that counted no bed-day has no fall rate."""

    from app.services.indicators import incident_rate

    assert incident_rate(0, None) is None
    assert incident_rate(2, None) is None


def test_zero_bed_days_is_none_too() -> None:
    from app.services.indicators import incident_rate

    assert incident_rate(0, 0.0) is None
    assert incident_rate(3, 0.0) is None


def test_a_real_zero_is_zero_and_must_not_be_suppressed() -> None:
    from app.services.indicators import incident_rate

    assert incident_rate(0, 40.0) == 0.0


# ------------------------------------------------------------------ the declaration
def test_the_eight_indicators_are_declared_and_computed() -> None:
    from app.core.indicators import BY_CODE
    from app.services.indicators import COMPUTERS

    expected = {
        "patient_falls": "per_1000_patient_days",
        "pressure_ulcers": "per_1000_patient_days",
        "medication_errors": "per_1000_patient_days",
        "sentinel_events": "incidents",
        "wrong_patient_events": "incidents",
        "look_alike_sound_alike": "incidents",
        "needle_stick_injuries": "incidents",
        "staff_injury_reports": "incidents",
    }
    for code, unit in expected.items():
        indicator = BY_CODE[code]
        assert indicator.unit == unit, code
        assert indicator.group == "safety", code
        assert indicator.standard == "NABH PSQ.3", code
        assert indicator.denominator, code
        assert code in COMPUTERS, code


def test_every_declared_indicator_has_a_computer() -> None:
    from app.core.indicators import INDICATORS
    from app.services.indicators import COMPUTERS

    assert sorted(indicator.code for indicator in INDICATORS) == sorted(COMPUTERS)


# ------------------------------------------------------------------ the coverage report
def test_the_three_families_the_register_unlocks_now_hold_their_data() -> None:
    from app.core.psq3 import PSQ3_FAMILIES

    families = {family.code: family for family in PSQ3_FAMILIES}
    assert families["patient_safety"].data_held is True
    assert families["medication_safety"].data_held is True
    assert families["staff_safety"].data_held is True
    for code in ("patient_safety", "medication_safety", "staff_safety"):
        # Holding the data and claiming something is still missing are contradictory.
        assert families[code].missing_data is None, code

    assert set(families["patient_safety"].served_by) == {
        "patient_falls",
        "pressure_ulcers",
        "sentinel_events",
        "wrong_patient_events",
    }
    assert set(families["medication_safety"].served_by) == {
        "medication_errors",
        "adverse_events_reported",
        "look_alike_sound_alike",
    }
    assert set(families["staff_safety"].served_by) == {
        "needle_stick_injuries",
        "staff_injury_reports",
    }


def test_the_report_counts_the_families_it_now_serves() -> None:
    from app.core.psq3 import coverage

    report = coverage()
    # Six at B123; B124's consent register and B125's feedback register each moved a
    # family from partial to fully reportable, and B126's theatre list gave the
    # outcomes family its last missing indicator (return to theatre), so it was eight
    # then - and B127's `ssi` site made the infection family the ninth. Every one of
    # the eleven families holds some of its data.
    assert report["families_fully_reportable"] == 9
    assert report["families_with_any_data"] == 11
    assert "patient_falls" in report["indicators_live"]
    assert "needle_stick_injuries" in report["indicators_live"]


def test_the_families_that_are_still_short_still_say_why() -> None:
    from app.core.psq3 import PSQ3_FAMILIES

    families = {family.code: family for family in PSQ3_FAMILIES}
    # The register did not pretend to be a theatre list or a consent register.
    assert "theatre" in families["utilisation"].missing_data.lower()
    assert "consent" in families["records"].missing_data.lower()
    # Patient experience was the family this test used to find empty; B125's feedback
    # register filled it, and the family now says so by holding its data.
    assert families["experience"].data_held is True
    assert families["experience"].missing_data is None
    # Surgical site infection needed procedures, which was not this table's job either:
    # B126 supplied the theatre list and B127 the `ssi` site, so the family is whole and
    # holds its data rather than naming a gap.
    assert families["infection"].data_held is True
    assert families["infection"].missing_data is None


# ------------------------------------------------------------------ the register table
def test_the_register_records_the_five_things_the_document_asked_for() -> None:
    from app.models.incident import Incident

    columns = Incident.__table__.columns
    for name in (
        "occurred_at",
        "reported_at",
        "person_kind",
        "category",
        "severity",
        "review_status",
        "closed_at",
        "recorded_by",
    ):
        assert name in columns, name
    for name in (
        "occurred_at",
        "reported_at",
        "person_kind",
        "category",
        "severity",
        "review_status",
        "recorded_by",
    ):
        assert columns[name].nullable is False, name
    # Nothing is stored that can disagree with the rows: no rate, no count, no
    # percentage.
    for name in ("rate", "count", "percentage"):
        assert name not in columns


def test_the_vocabularies_are_named_sets() -> None:
    from app.models.incident import (
        INCIDENT_CATEGORIES,
        INCIDENT_PERSON_KINDS,
        INCIDENT_REVIEW_STATUSES,
        INCIDENT_SEVERITIES,
    )

    assert INCIDENT_PERSON_KINDS == ("patient", "staff", "visitor")
    assert INCIDENT_SEVERITIES == (
        "near_miss",
        "minor",
        "moderate",
        "severe",
        "sentinel",
    )
    assert INCIDENT_REVIEW_STATUSES == ("open", "under_review", "closed")
    # Every pinned category names a person kind that exists, and "other" is the only
    # one that does not pin a person.
    for category, person in INCIDENT_CATEGORIES.items():
        if person is not None:
            assert person in INCIDENT_PERSON_KINDS, category
    assert [c for c, p in INCIDENT_CATEGORIES.items() if p is None] == ["other"]


def _check_sql(name: str) -> str:
    from app.models.incident import Incident

    for constraint in Incident.__table__.constraints:
        if constraint.__class__.__name__ == "CheckConstraint" and constraint.name == name:
            return str(constraint.sqltext)
    raise AssertionError(f"no check constraint named {name}")


def test_a_category_pinned_to_a_person_kind_cannot_be_recorded_against_another() -> None:
    sql = _check_sql("ck_Incident_category_matches_person_kind")
    # A fall is a patient incident and a needle-stick is a staff injury, in the
    # database and not only in a docstring.
    assert "(category <> 'fall' OR person_kind = 'patient')" in sql
    assert "(category <> 'needle_stick' OR person_kind = 'staff')" in sql


def test_a_staff_incident_carries_no_admission() -> None:
    sql = _check_sql("ck_Incident_staff_incident_has_no_admission")
    assert "person_kind <> 'staff'" in sql
    assert "admission_id IS NULL" in sql


def test_a_report_cannot_precede_the_incident_it_reports() -> None:
    sql = _check_sql("ck_Incident_reported_not_before_occurred")
    assert "reported_at >= occurred_at" in sql


def test_closed_means_closed_on_a_date_and_a_date_means_closed() -> None:
    sql = _check_sql("ck_Incident_closed_at_iff_closed")
    assert "review_status = 'closed'" in sql
    assert "closed_at IS NOT NULL" in sql


def test_the_vocabularies_are_pinned_by_check_constraints() -> None:
    assert "'sentinel'" in _check_sql("ck_Incident_severity_known")
    assert "'needle_stick'" in _check_sql("ck_Incident_category_known")
    assert "'visitor'" in _check_sql("ck_Incident_person_kind_known")
    assert "'under_review'" in _check_sql("ck_Incident_review_status_known")


def test_the_same_incident_cannot_be_recorded_twice_against_an_admission() -> None:
    from app.models.incident import Incident

    unique = [
        constraint
        for constraint in Incident.__table__.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    ]
    keys = [
        sorted(column.name for column in constraint.columns) for constraint in unique
    ]
    assert ["admission_id", "category", "occurred_at"] in keys


def _insert_rejected(**overrides) -> str:
    """Try to insert one incident and return the error the database raised."""

    async def scenario() -> str:
        from sqlalchemy.exc import IntegrityError
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        import app.models  # noqa: F401
        from app.models.base import Base
        from app.models.incident import Incident
        from app.models.user import User

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            now = datetime(2026, 11, 1, tzinfo=UTC)
            user = User(
                username="qa-reporter",
                password_hash="x",
                full_name="QA Reporter",
                created_at=now,
                updated_at=now,
            )
            session.add(user)
            await session.flush()
            fields = {
                "occurred_at": _day(2),
                "reported_at": _day(2),
                "person_kind": "patient",
                "category": "fall",
                "severity": "minor",
                "review_status": "open",
                "recorded_by": user.id,
            }
            fields.update(overrides)
            session.add(Incident(**fields))
            try:
                await session.commit()
            except IntegrityError as error:
                await session.rollback()
                await engine.dispose()
                return str(error.orig)
        await engine.dispose()
        return ""

    return asyncio.run(scenario())


def test_the_database_refuses_a_fall_recorded_against_a_staff_member() -> None:
    error = _insert_rejected(person_kind="staff", category="fall")
    assert error, "the database accepted a fall recorded against a staff member"
    assert "ck_Incident_category_matches_person_kind" in error or "CHECK" in error.upper()


def test_the_database_refuses_a_needle_stick_recorded_against_a_patient() -> None:
    error = _insert_rejected(person_kind="patient", category="needle_stick")
    assert error, "the database accepted a needle-stick recorded against a patient"


def test_the_database_refuses_a_closed_review_with_no_closing_date() -> None:
    error = _insert_rejected(review_status="closed", closed_at=None)
    assert error, "the database accepted a closed review with no closing date"


def test_the_database_refuses_a_closing_date_on_an_open_review() -> None:
    error = _insert_rejected(review_status="open", closed_at=_day(3))
    assert error, "the database accepted an open review that says when it closed"


def test_the_database_refuses_a_report_that_precedes_the_incident() -> None:
    error = _insert_rejected(occurred_at=_day(4), reported_at=_day(3))
    assert error, "the database accepted a report stamped before the incident"


def test_the_database_refuses_an_unknown_severity() -> None:
    error = _insert_rejected(severity="catastrophic")
    assert error, "the database accepted a severity the register does not define"


def test_the_database_refuses_a_staff_incident_against_an_admission() -> None:
    async def scenario() -> str:
        from sqlalchemy.exc import IntegrityError
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        import app.models  # noqa: F401
        from app.models.admission import Admission
        from app.models.bed import Bed
        from app.models.base import Base
        from app.models.incident import Incident
        from app.models.patient import Patient
        from app.models.user import User

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            now = datetime(2026, 11, 1, tzinfo=UTC)
            patient = Patient(
                patient_number="P-001",
                first_name="Asha",
                last_name="Rao",
                gender="female",
                created_at=now,
                updated_at=now,
            )
            bed = Bed(
                bed_number="B-1",
                occupancy_status="occupied",
                created_at=now,
                updated_at=now,
            )
            user = User(
                username="qa-nurse",
                password_hash="x",
                full_name="QA Nurse",
                created_at=now,
                updated_at=now,
            )
            session.add_all([patient, bed, user])
            await session.flush()
            admission = Admission(
                patient_id=patient.id,
                admission_number="A-001",
                admission_datetime=_day(1),
                bed_id=bed.id,
                admitted_by=user.id,
                admission_status="admitted",
                admission_year=2026,
                created_at=_day(1),
                updated_at=_day(1),
            )
            session.add(admission)
            await session.flush()
            session.add(
                Incident(
                    occurred_at=_day(2),
                    reported_at=_day(2),
                    person_kind="staff",
                    category="needle_stick",
                    severity="moderate",
                    review_status="open",
                    admission_id=admission.id,
                    recorded_by=user.id,
                )
            )
            try:
                await session.commit()
            except IntegrityError as error:
                await session.rollback()
                await engine.dispose()
                return str(error.orig)
        await engine.dispose()
        return ""

    error = asyncio.run(scenario())
    assert error, "the database accepted a staff incident recorded against an admission"


def test_the_migration_builds_on_the_hand_hygiene_audit() -> None:
    import runpy
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0049_incident_register.py"
    )
    namespace = runpy.run_path(str(path))
    assert namespace["revision"] == "0049_incident_register"
    assert namespace["down_revision"] == "0048_hand_hygiene_audit"


# ------------------------------------------------------------------ against a database
async def _seed(session):
    """One ten-day admission in November, and five incidents across three families."""

    from app.models.admission import Admission
    from app.models.bed import Bed
    from app.models.discharge import Discharge
    from app.models.incident import Incident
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

    admission = Admission(
        patient_id=patient.id,
        admission_number="A-001",
        admission_datetime=_day(1),
        bed_id=bed.id,
        admitted_by=user.id,
        admission_status="admitted",
        admission_year=2026,
        created_at=_day(1),
        updated_at=_day(1),
    )
    session.add(admission)
    await session.flush()
    # Ten bed-days inside November: 1st to the 11th.
    session.add(
        Discharge(
            admission_id=admission.id,
            discharge_number="D-001",
            discharge_datetime=_day(11),
            discharge_status="discharged",
            discharged_by=user.id,
            created_at=_day(11),
            updated_at=_day(11),
        )
    )

    session.add_all(
        [
            # Two patient falls, one of them a sentinel event.
            Incident(
                occurred_at=_day(3),
                reported_at=_day(3),
                person_kind="patient",
                category="fall",
                severity="sentinel",
                review_status="closed",
                closed_at=_day(9),
                admission_id=admission.id,
                recorded_by=user.id,
            ),
            Incident(
                occurred_at=_day(5),
                reported_at=_day(6),
                person_kind="patient",
                category="fall",
                severity="minor",
                review_status="open",
                admission_id=admission.id,
                recorded_by=user.id,
            ),
            # One medication error and one look-alike confusion.
            Incident(
                occurred_at=_day(4),
                reported_at=_day(4),
                person_kind="patient",
                category="medication_error",
                severity="moderate",
                review_status="under_review",
                admission_id=admission.id,
                recorded_by=user.id,
            ),
            Incident(
                occurred_at=_day(7),
                reported_at=_day(7),
                person_kind="patient",
                category="look_alike_sound_alike",
                severity="near_miss",
                review_status="open",
                admission_id=admission.id,
                recorded_by=user.id,
            ),
            # Two staff incidents, one of them a needle-stick.
            Incident(
                occurred_at=_day(8),
                reported_at=_day(8),
                person_kind="staff",
                category="needle_stick",
                severity="moderate",
                review_status="open",
                recorded_by=user.id,
            ),
            Incident(
                occurred_at=_day(9),
                reported_at=_day(10),
                person_kind="staff",
                category="other",
                severity="minor",
                review_status="closed",
                closed_at=_day(12),
                recorded_by=user.id,
            ),
            # Outside the period: not this month's fall.
            Incident(
                occurred_at=_day(40),
                reported_at=_day(40),
                person_kind="patient",
                category="fall",
                severity="minor",
                review_status="open",
                recorded_by=user.id,
            ),
        ]
    )
    await session.commit()


def _run(computer: str, seed: bool = True):
    """Run one indicator against a fresh in-memory database."""

    async def scenario():
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        import app.models  # noqa: F401
        from app.models.base import Base
        from app.services import indicators

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            if seed:
                await _seed(session)
            value = await getattr(indicators, computer)(session, MONTH_START, MONTH_END)
        await engine.dispose()
        return value

    return asyncio.run(scenario())


def test_against_a_database_the_fall_rate_divides_by_the_bed_days() -> None:
    # Two falls inside November over ten bed-days = 200.0 per 1,000. The third fall
    # is in December and is not this month's.
    assert _run("patient_falls") == 200.0


def test_against_a_database_the_medication_error_rate_is_read_from_the_register() -> None:
    # One medication error over ten bed-days = 100.0 per 1,000.
    assert _run("medication_errors") == 100.0


def test_against_a_database_a_category_with_no_incident_is_a_real_zero() -> None:
    # Bed-days exist and no pressure ulcer was recorded: 0.0, not None.
    assert _run("pressure_ulcers") == 0.0


def test_against_a_database_the_sentinel_count_spans_person_kinds() -> None:
    assert _run("sentinel_events") == 1


def test_against_a_database_the_look_alike_count_reads_its_own_category() -> None:
    assert _run("look_alike_sound_alike") == 1


def test_against_a_database_staff_injuries_are_counted_separately_from_patients() -> None:
    assert _run("needle_stick_injuries") == 1
    assert _run("staff_injury_reports") == 2


def test_against_a_database_wrong_patient_events_are_zero_when_none_were_recorded() -> None:
    assert _run("wrong_patient_events") == 0


def test_against_an_empty_database_the_rates_are_unavailable_not_zero() -> None:
    """No register and no bed-days: both halves are missing, so the rate is None."""

    assert _run("patient_falls", seed=False) is None
    assert _run("medication_errors", seed=False) is None
