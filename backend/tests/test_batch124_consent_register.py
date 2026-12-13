"""Gate tests for batch B124: the consent register, and the records family it moves.

`docs/NABH-PSQ3.md` ranks what would move each PSQ.3 family, cheapest first. Its third
item was "one table linked to procedure", and it is what the "Records and consent"
family was short of: certificate issuance was already recorded, but not the consent
that should precede a procedure.

The rules this batch exists to hold:

* **No discharged episodes is ``None``, not ``0.0``.** A month with no discharge is
  not a month in which nobody consented.
* **Episodes with no consent at all is ``0.0``.** That is the figure a records audit
  exists to surface, and it must not be suppressed.
* **A refused consent is a documented decision and counts as covered.** The register's
  job is the record, not the answer.
* **A consent belongs to exactly one episode** - never neither, never both.
* **A procedure consent names the procedure**, because HHMS keeps no procedure master.
* **Withdrawn means withdrawn on a date, and a withdrawal cannot precede its consent.**
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

MONTH_START = datetime(2026, 11, 1, tzinfo=UTC)
MONTH_END = datetime(2026, 12, 1, tzinfo=UTC)


def _day(offset: float) -> datetime:
    return MONTH_START + timedelta(days=offset)


# ------------------------------------------------------------------ the coverage
def test_coverage_is_the_share_of_episodes_with_a_consent_on_file() -> None:
    from app.services.indicators import consent_coverage

    assert consent_coverage([1, 2, 3], [1, 3]) == 66.67


def test_coverage_over_no_episodes_is_unavailable_not_zero() -> None:
    from app.services.indicators import consent_coverage

    assert consent_coverage([], []) is None


def test_every_episode_discharged_with_no_consent_at_all_is_a_real_zero() -> None:
    from app.services.indicators import consent_coverage

    assert consent_coverage([7, 8], []) == 0.0


def test_every_episode_covered_is_a_hundred_percent() -> None:
    from app.services.indicators import consent_coverage

    assert consent_coverage([7, 8], [7, 8]) == 100.0


def test_a_repeated_consent_row_does_not_count_an_episode_twice() -> None:
    from app.services.indicators import consent_coverage

    # Two consent rows against admission 1, none against admission 2: one of two
    # episodes is covered, not two of three.
    assert consent_coverage([1, 2], [1, 1]) == 50.0


def test_coverage_ignores_a_consent_against_an_episode_not_discharged() -> None:
    from app.services.indicators import consent_coverage

    assert consent_coverage([1, 2], [3]) == 0.0


# ------------------------------------------------------------------ the counts
def _row(offset: float, status: str):
    return (_day(offset), status)


def test_the_consent_count_takes_every_status() -> None:
    from app.services.indicators import count_consents

    rows = [_row(2, "obtained"), _row(3, "refused"), _row(4, "withdrawn")]
    assert count_consents(rows, MONTH_START, MONTH_END) == 3


def test_the_refusal_count_takes_refused_and_withdrawn_and_nothing_else() -> None:
    from app.services.indicators import count_consents

    rows = [
        _row(2, "obtained"),
        _row(3, "refused"),
        _row(4, "withdrawn"),
        _row(5, "refused"),
    ]
    assert count_consents(
        rows, MONTH_START, MONTH_END, statuses=("refused", "withdrawn")
    ) == 3


def test_a_consent_outside_the_period_is_not_this_months_consent() -> None:
    from app.services.indicators import count_consents

    rows = [_row(-2, "obtained"), _row(2, "obtained"), _row(31, "obtained")]
    assert count_consents(rows, MONTH_START, MONTH_END) == 1


def test_the_period_is_half_open_so_a_row_at_the_end_is_next_months() -> None:
    from app.services.indicators import count_consents

    rows = [(_day(0), "obtained"), (_day(30), "obtained")]
    assert count_consents(rows, MONTH_START, MONTH_END) == 1


def test_an_inverted_period_counts_nothing() -> None:
    from app.services.indicators import count_consents

    rows = [_row(2, "obtained")]
    assert count_consents(rows, MONTH_END, MONTH_START) == 0


def test_no_rows_count_as_zero_recorded() -> None:
    from app.services.indicators import count_consents

    assert count_consents([], MONTH_START, MONTH_END) == 0


def test_an_inverted_period_reports_no_coverage_rather_than_a_query() -> None:
    from app.services.indicators import consent_coverage_inpatient

    # No session is touched: there is no window to measure.
    assert asyncio.run(consent_coverage_inpatient(None, MONTH_END, MONTH_START)) is None


# ------------------------------------------------------------------ against a database
async def _seed(session) -> None:
    """Two discharged episodes, a consent against one of them."""

    from app.models.consent import Consent
    from app.models.discharge import Discharge
    from app.models.user import User

    now = MONTH_START
    user = User(
        username="qa-consent",
        password_hash="x",
        full_name="QA Consent",
        created_at=now,
        updated_at=now,
    )
    session.add(user)
    await session.flush()
    session.add_all(
        [
            Discharge(
                admission_id=1,
                discharge_number="D-1",
                discharge_datetime=_day(5),
                discharge_status="discharged",
                discharged_by=user.id,
                created_at=_day(5),
                updated_at=_day(5),
            ),
            Discharge(
                admission_id=2,
                discharge_number="D-2",
                discharge_datetime=_day(6),
                discharge_status="discharged",
                discharged_by=user.id,
                created_at=_day(5),
                updated_at=_day(5),
            ),
            Consent(
                patient_id=1,
                admission_id=1,
                consent_type="procedure",
                procedure_name="Incision and drainage",
                status="obtained",
                consent_at=_day(1),
                obtained_by=user.id,
            ),
        ]
    )
    await session.commit()


def _coverage_from_register() -> float | None:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models  # noqa: F401
    from app.models.base import Base
    from app.services.indicators import consent_coverage_inpatient

    async def scenario() -> float | None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            await _seed(session)
            value = await consent_coverage_inpatient(session, MONTH_START, MONTH_END)
        await engine.dispose()
        return value

    return asyncio.run(scenario())


def test_against_a_database_the_coverage_is_read_from_the_register() -> None:
    # One of the two discharged episodes carries a consent.
    assert _coverage_from_register() == 50.0


def test_against_an_empty_database_the_coverage_is_unavailable_not_zero() -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models  # noqa: F401
    from app.models.base import Base
    from app.services.indicators import consent_coverage_inpatient

    async def scenario() -> float | None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            value = await consent_coverage_inpatient(session, MONTH_START, MONTH_END)
        await engine.dispose()
        return value

    assert asyncio.run(scenario()) is None


def _counts_from_register() -> tuple[int, int]:
    """(consents recorded, refusals and withdrawals) read from the register."""

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models  # noqa: F401
    from app.models.base import Base
    from app.models.consent import Consent
    from app.models.user import User
    from app.services.indicators import consent_refusals, consents_recorded

    async def scenario() -> tuple[int, int]:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            user = User(
                username="qa-counter",
                password_hash="x",
                full_name="QA Counter",
                created_at=_day(0),
                updated_at=_day(0),
            )
            session.add(user)
            await session.flush()
            session.add_all(
                [
                    Consent(
                        patient_id=1,
                        admission_id=1,
                        consent_type="procedure",
                        procedure_name="Dressing",
                        status="obtained",
                        consent_at=_day(1),
                        obtained_by=user.id,
                    ),
                    Consent(
                        patient_id=2,
                        admission_id=2,
                        consent_type="procedure",
                        procedure_name="Suturing",
                        status="refused",
                        consent_at=_day(2),
                        obtained_by=user.id,
                    ),
                    Consent(
                        patient_id=3,
                        admission_id=3,
                        consent_type="photography",
                        status="withdrawn",
                        consent_at=_day(3),
                        withdrawn_at=_day(4),
                        obtained_by=user.id,
                    ),
                ]
            )
            await session.commit()
            recorded = await consents_recorded(session, MONTH_START, MONTH_END)
            refusals = await consent_refusals(session, MONTH_START, MONTH_END)
        await engine.dispose()
        return recorded, refusals

    return asyncio.run(scenario())


def test_against_a_database_the_counts_are_read_from_the_register() -> None:
    assert _counts_from_register() == (3, 2)


def test_a_cancelled_discharge_is_not_an_episode_the_coverage_counts() -> None:
    """The episode did not end, so there is no discharge to check a consent against."""

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models  # noqa: F401
    from app.models.base import Base
    from app.models.discharge import Discharge
    from app.services.indicators import consent_coverage_inpatient

    async def scenario() -> float | None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            session.add(
                Discharge(
                    admission_id=9,
                    discharge_number="D-9",
                    discharge_datetime=_day(4),
                    discharge_status="cancelled",
                    discharged_by=1,
                    created_at=_day(4),
                    updated_at=_day(4),
                )
            )
            await session.commit()
            value = await consent_coverage_inpatient(session, MONTH_START, MONTH_END)
        await engine.dispose()
        return value

    assert asyncio.run(scenario()) is None


# ------------------------------------------------------------------ the constraints
def _check_sql(name: str) -> str:
    """The SQL of one CHECK constraint on the Consent table."""

    from app.models.consent import Consent

    for constraint in Consent.__table__.constraints:
        if constraint.name == name:
            return str(constraint.sqltext)
    raise AssertionError(f"no constraint named {name}")


def test_a_consent_belongs_to_exactly_one_episode() -> None:
    sql = _check_sql("ck_Consent_one_episode")
    assert "admission_id IS NOT NULL AND visit_id IS NULL" in sql
    assert "admission_id IS NULL AND visit_id IS NOT NULL" in sql


def test_a_procedure_consent_names_the_procedure() -> None:
    sql = _check_sql("ck_Consent_procedure_named")
    assert "consent_type <> 'procedure'" in sql
    assert "procedure_name IS NOT NULL" in sql


def test_the_witness_is_required_only_where_the_law_expects_one() -> None:
    sql = _check_sql("ck_Consent_witness_present")
    assert "'hiv_testing'" in sql
    assert "'research'" in sql
    assert "'procedure'" not in sql


def test_withdrawn_means_withdrawn_on_a_date_and_a_date_means_withdrawn() -> None:
    sql = _check_sql("ck_Consent_withdrawn_at_iff_withdrawn")
    assert "status = 'withdrawn'" in sql
    assert "withdrawn_at IS NOT NULL" in sql


def test_a_withdrawal_cannot_precede_the_consent_it_withdraws() -> None:
    sql = _check_sql("ck_Consent_withdrawal_not_before_consent")
    assert "withdrawn_at >= consent_at" in sql


def test_the_vocabularies_are_pinned_by_check_constraints() -> None:
    assert "'blood_transfusion'" in _check_sql("ck_Consent_type_known")
    assert "'withdrawn'" in _check_sql("ck_Consent_status_known")


def test_the_same_decision_cannot_be_recorded_twice_for_one_patient() -> None:
    from app.models.consent import Consent

    unique = [
        constraint
        for constraint in Consent.__table__.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    ]
    keys = [
        sorted(column.name for column in constraint.columns) for constraint in unique
    ]
    assert ["consent_at", "consent_type", "patient_id"] in keys


def _insert_rejected(**overrides) -> str:
    """Try to insert one consent and return the error the database raised."""

    async def scenario() -> str:
        from sqlalchemy.exc import IntegrityError
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        import app.models  # noqa: F401
        from app.models.base import Base
        from app.models.consent import Consent
        from app.models.user import User

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            now = _day(0)
            user = User(
                username="qa-taker",
                password_hash="x",
                full_name="QA Taker",
                created_at=now,
                updated_at=now,
            )
            session.add(user)
            await session.flush()
            fields = {
                "patient_id": 1,
                "admission_id": 1,
                "visit_id": None,
                "consent_type": "procedure",
                "procedure_name": "Dressing under sedation",
                "status": "obtained",
                "consent_at": _day(2),
                "withdrawn_at": None,
                "obtained_by": user.id,
            }
            fields.update(overrides)
            session.add(Consent(**fields))
            try:
                await session.commit()
            except IntegrityError as error:
                await session.rollback()
                await engine.dispose()
                return str(error.orig)
        await engine.dispose()
        return ""

    return asyncio.run(scenario())


def test_the_database_accepts_a_well_formed_consent() -> None:
    # The control: if this row were refused, every refusal test below would pass for
    # the wrong reason.
    assert _insert_rejected() == ""


def test_the_database_refuses_a_consent_against_no_episode() -> None:
    error = _insert_rejected(admission_id=None, visit_id=None)
    assert error, "the database accepted a consent belonging to no episode"


def test_the_database_refuses_a_consent_against_two_episodes() -> None:
    error = _insert_rejected(admission_id=1, visit_id=2)
    assert error, "the database accepted a consent against an admission and a visit"


def test_the_database_refuses_a_procedure_consent_with_no_procedure() -> None:
    error = _insert_rejected(procedure_name=None)
    assert error, "the database accepted a procedure consent naming no procedure"


def test_the_database_refuses_a_procedure_consent_naming_a_blank_procedure() -> None:
    error = _insert_rejected(procedure_name="   ")
    assert error, "the database accepted a procedure consent naming only whitespace"


def test_the_database_refuses_hiv_testing_consent_with_no_witness() -> None:
    error = _insert_rejected(
        consent_type="hiv_testing", procedure_name=None, witness_name=None
    )
    assert error, "the database accepted HIV testing consent with no witness"


def test_the_database_accepts_hiv_testing_consent_with_a_witness() -> None:
    assert (
        _insert_rejected(
            consent_type="hiv_testing",
            procedure_name=None,
            witness_name="Sister A. Rao",
        )
        == ""
    )


def test_the_database_accepts_a_procedure_consent_with_no_witness() -> None:
    # A blank witness on a procedure consent is a fact the register records, not a row
    # it refuses - only the two law-expected types require one.
    assert _insert_rejected(witness_name=None) == ""


def test_the_database_refuses_a_withdrawal_with_no_date() -> None:
    error = _insert_rejected(status="withdrawn", withdrawn_at=None)
    assert error, "the database accepted a withdrawal with no date"


def test_the_database_refuses_a_withdrawal_date_on_a_consent_that_stands() -> None:
    error = _insert_rejected(status="obtained", withdrawn_at=_day(3))
    assert error, "the database accepted a withdrawal date on an obtained consent"


def test_the_database_refuses_a_withdrawal_before_the_consent() -> None:
    error = _insert_rejected(status="withdrawn", withdrawn_at=_day(1))
    assert error, "the database accepted a withdrawal dated before the consent"


def test_the_database_refuses_an_unknown_consent_type() -> None:
    error = _insert_rejected(consent_type="vibes")
    assert error, "the database accepted a consent type nobody declared"


# ------------------------------------------------------------------ the migration
def test_the_migration_is_the_new_head() -> None:
    import importlib.util
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0050_consent_register.py"
    )
    spec = importlib.util.spec_from_file_location("migration_0050", path)
    assert spec and spec.loader
    namespace = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(namespace)
    assert namespace.revision == "0050_consent_register"
    assert namespace.down_revision == "0049_incident_register"


# ------------------------------------------------------------------ the spine
def test_the_spine_carries_the_three_consent_indicators() -> None:
    from app.core.indicators import BY_CODE, INDICATORS

    # 32 when this batch landed; B125's feedback register added four more.
    assert len(INDICATORS) == 43  # B127 added ssi_rate
    for code in (
        "consent_coverage_inpatient",
        "consents_recorded",
        "consent_refusals",
    ):
        assert code in BY_CODE
        assert BY_CODE[code].group == "records"
        assert BY_CODE[code].numerator.strip()
        assert BY_CODE[code].denominator.strip()


def test_the_records_family_now_serves_the_consent_indicators() -> None:
    from app.core.psq3 import PSQ3_FAMILIES

    families = {family.code: family for family in PSQ3_FAMILIES}
    records = families["records"]
    assert "consent_coverage_inpatient" in records.served_by
    assert "consent_refusals" in records.served_by
    # The family is still short of two of its three indicators, and says which.
    assert records.data_held is False
    assert "Medical record completeness" in records.missing_data
    assert "certificate turnaround" in records.missing_data
    assert "A consent register." not in records.missing_data
