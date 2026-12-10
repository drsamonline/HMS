"""Gate tests for batch B122: the hand hygiene audit, and the compliance rate.

B121 put a register behind three of the infection family's five PSQ.3 indicators and
left the family naming two it could not produce: surgical site infection, which
divides by procedures HHMS does not record, and hand hygiene compliance, which needs
an audit of opportunities. `HandHygieneObservation` is that audit.

The rules this batch exists to hold:

* **No audit is ``None``, not ``0.0``.** A ward nobody watched is not a ward that
  fails to wash its hands, and it is certainly not a perfect one.
* **Zero opportunities is ``None`` too.** A session that saw nobody in the bay is a
  real observation and not an exposure: 0/0 has no percentage.
* **A real zero is ``0.0``.** Ten moments watched, none performed, is the number a
  hospital most needs to see.
* **The percentage is computed, never stored.** A stored rate can disagree with the
  two counts beside it.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

MONTH_START = datetime(2026, 11, 1, tzinfo=UTC)
MONTH_END = datetime(2026, 12, 1, tzinfo=UTC)


def _day(offset: float) -> datetime:
    return MONTH_START + timedelta(days=offset)


# ------------------------------------------------------------------ the rate itself
def test_compliance_is_performed_over_opportunities_as_a_percentage() -> None:
    from app.services.indicators import hand_hygiene_compliance_from_sessions

    sessions = [(_day(2), 20, 15), (_day(3), 20, 17)]
    # 32 of 40 moments = 80.0%
    assert (
        hand_hygiene_compliance_from_sessions(sessions, MONTH_START, MONTH_END) == 80.0
    )


def test_compliance_is_rounded_to_two_places() -> None:
    from app.services.indicators import hand_hygiene_compliance_from_sessions

    # 2 of 3 is 66.666...%
    assert (
        hand_hygiene_compliance_from_sessions([(_day(1), 3, 2)], MONTH_START, MONTH_END)
        == 66.67
    )


def test_no_audit_is_none_and_not_a_zero() -> None:
    """The whole point: an unwatched ward is not a non-compliant one."""

    from app.services.indicators import hand_hygiene_compliance_from_sessions

    assert hand_hygiene_compliance_from_sessions([], MONTH_START, MONTH_END) is None


def test_zero_opportunities_is_none_even_though_the_session_is_real() -> None:
    from app.services.indicators import hand_hygiene_compliance_from_sessions

    # A session was held and saw nobody: 0/0 has no percentage, and 0.0 or 100.0
    # would both be inventions.
    assert (
        hand_hygiene_compliance_from_sessions([(_day(4), 0, 0)], MONTH_START, MONTH_END)
        is None
    )


def test_a_real_zero_is_zero_and_must_not_be_suppressed() -> None:
    from app.services.indicators import hand_hygiene_compliance_from_sessions

    assert (
        hand_hygiene_compliance_from_sessions(
            [(_day(5), 10, 0)], MONTH_START, MONTH_END
        )
        == 0.0
    )


def test_a_perfect_month_is_one_hundred() -> None:
    from app.services.indicators import hand_hygiene_compliance_from_sessions

    assert (
        hand_hygiene_compliance_from_sessions(
            [(_day(6), 12, 12), (_day(7), 8, 8)], MONTH_START, MONTH_END
        )
        == 100.0
    )


def test_a_session_outside_the_period_is_not_this_months_session() -> None:
    from app.services.indicators import hand_hygiene_compliance_from_sessions

    sessions = [(_day(40), 10, 0), (_day(2), 10, 9)]
    # Only the November session counts: 9 of 10, not 9 of 20.
    assert (
        hand_hygiene_compliance_from_sessions(sessions, MONTH_START, MONTH_END) == 90.0
    )


def test_the_period_is_half_open() -> None:
    from app.services.indicators import hand_hygiene_compliance_from_sessions

    # A session on the last day belongs to November; one on 1 December does not.
    # November has 30 days, so _day(29) is 30 November and _day(30) is 1 December.
    sessions = [(_day(29), 10, 5), (_day(30), 10, 10)]
    assert (
        hand_hygiene_compliance_from_sessions(sessions, MONTH_START, MONTH_END) == 50.0
    )


def test_an_inverted_period_is_none() -> None:
    from app.services.indicators import hand_hygiene_compliance_from_sessions

    assert (
        hand_hygiene_compliance_from_sessions(
            [(_day(2), 10, 10)], MONTH_END, MONTH_START
        )
        is None
    )


# ------------------------------------------------------------------ the declaration
def test_the_indicator_is_declared_and_computed() -> None:
    from app.core.indicators import BY_CODE
    from app.services.indicators import COMPUTERS

    indicator = BY_CODE["hand_hygiene_compliance"]
    assert indicator.unit == "percent"
    assert indicator.group == "safety"
    assert indicator.standard == "NABH PSQ.3"
    assert indicator.denominator
    assert "hand_hygiene_compliance" in COMPUTERS


def test_every_declared_indicator_has_a_computer() -> None:
    from app.core.indicators import INDICATORS
    from app.services.indicators import COMPUTERS

    assert sorted(indicator.code for indicator in INDICATORS) == sorted(COMPUTERS)


# ------------------------------------------------------------------ the coverage report
def test_the_coverage_report_now_serves_four_of_the_five_infection_indicators() -> None:
    from app.core.psq3 import coverage

    infection = next(
        family for family in coverage()["families"] if family["code"] == "infection"
    )
    # Surgical site infection is still not reportable, so the family still says so
    # rather than claiming the whole family.
    assert infection["data_held"] is False
    assert infection["served_by"] == [
        "vap_rate",
        "cauti_rate",
        "bsi_rate",
        "hand_hygiene_compliance",
    ]
    assert "surgical site" in infection["missing_data"].lower()
    # Hand hygiene is no longer missing, and the report must stop saying it is.
    assert "hand hygiene compliance needs an audit" not in infection["missing_data"]
    assert "hand hygiene audit are no longer missing" in infection["missing_data"]


# ------------------------------------------------------------------ the register table
def test_the_register_records_a_session_not_a_moment() -> None:
    from app.models.hand_hygiene_observation import HandHygieneObservation

    columns = HandHygieneObservation.__table__.columns
    for name in (
        "ward",
        "shift",
        "observed_on",
        "opportunities",
        "compliant",
        "observer_id",
    ):
        assert name in columns
    # There is no stored percentage, so none can disagree with the counts.
    assert "compliance" not in columns
    assert "percentage" not in columns
    for name in (
        "ward",
        "shift",
        "observed_on",
        "opportunities",
        "compliant",
        "observer_id",
    ):
        assert columns[name].nullable is False


def test_one_ward_cannot_be_audited_twice_on_one_shift_of_one_day() -> None:
    from app.models.hand_hygiene_observation import HandHygieneObservation

    unique = [
        constraint
        for constraint in HandHygieneObservation.__table__.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    ]
    keys = [
        sorted(column.name for column in constraint.columns) for constraint in unique
    ]
    assert ["observed_on", "shift", "ward"] in keys


def test_compliant_can_never_exceed_the_opportunities_it_came_from() -> None:
    from app.models.hand_hygiene_observation import HandHygieneObservation

    checks = [
        str(constraint.sqltext)
        for constraint in HandHygieneObservation.__table__.constraints
        if constraint.__class__.__name__ == "CheckConstraint"
    ]
    assert any("compliant <= opportunities" in text for text in checks)
    assert any("opportunities >= 0" in text for text in checks)


def test_the_shifts_are_a_named_set() -> None:
    from app.models.hand_hygiene_observation import HAND_HYGIENE_SHIFTS

    assert HAND_HYGIENE_SHIFTS == ("morning", "evening", "night")


def test_the_migration_builds_on_the_infection_register() -> None:
    import runpy
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0048_hand_hygiene_audit.py"
    )
    namespace = runpy.run_path(str(path))
    assert namespace["revision"] == "0048_hand_hygiene_audit"
    assert namespace["down_revision"] == "0047_infection_register"


# ------------------------------------------------------------------ against a database
async def _seed(session):
    """Three audit sessions in November: 10/20, 5/10, and one that saw nobody."""

    from app.models.hand_hygiene_observation import HandHygieneObservation
    from app.models.user import User

    now = datetime(2026, 11, 1, tzinfo=UTC)
    user = User(
        username="qa-auditor",
        password_hash="x",
        full_name="QA Auditor",
        created_at=now,
        updated_at=now,
    )
    session.add(user)
    await session.flush()
    rows = [
        HandHygieneObservation(
            ward="Ward A",
            shift="morning",
            observed_on=datetime(2026, 11, 3, tzinfo=UTC),
            opportunities=20,
            compliant=10,
            observer_id=user.id,
        ),
        HandHygieneObservation(
            ward="Ward A",
            shift="evening",
            observed_on=datetime(2026, 11, 3, tzinfo=UTC),
            opportunities=10,
            compliant=5,
            observer_id=user.id,
        ),
        HandHygieneObservation(
            ward="Ward B",
            shift="morning",
            observed_on=datetime(2026, 11, 4, tzinfo=UTC),
            opportunities=0,
            compliant=0,
            observer_id=user.id,
        ),
    ]
    session.add_all(rows)
    await session.commit()
    return user


def test_against_a_database_the_rate_is_read_from_the_register() -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.models.base import Base
    from app.services.indicators import hand_hygiene_compliance

    async def scenario() -> float | None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            await _seed(session)
            value = await hand_hygiene_compliance(session, MONTH_START, MONTH_END)
        await engine.dispose()
        return value

    # 15 compliant of 30 opportunities; the session that saw nobody adds nothing.
    assert asyncio.run(scenario()) == 50.0


def test_against_an_empty_database_the_rate_is_unavailable_not_zero() -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.models.base import Base
    from app.services.indicators import hand_hygiene_compliance

    async def scenario() -> float | None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            value = await hand_hygiene_compliance(session, MONTH_START, MONTH_END)
        await engine.dispose()
        return value

    assert asyncio.run(scenario()) is None
