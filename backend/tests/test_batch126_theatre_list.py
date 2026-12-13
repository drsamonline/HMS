"""Gate tests for batch B126: the theatre list, and the three figures it unlocks.

`docs/NABH-PSQ3.md` ends its ranked list with the most expensive item - "a theatre
list with planned and actual times" - and names four things waiting on it: theatre
utilisation, cancelled procedures, return to theatre, and the surgical-site-infection
denominator the infection family has named as missing since B121.

The rules this batch exists to hold:

* **Utilisation divides by what was booked**, not by a day length this product would
  have had to invent, and a cancelled case lowers it because its slot was idle.
* **No booked minutes is ``None``, not ``0%``.** A month with no list is not a month
  of idle theatres.
* **A case still sitting as ``scheduled`` is not a cancellation and not a success**:
  the cancellation denominator is the cases decided.
* **A return to theatre is measured against the operation before it on the same
  admission**, inside thirty days, and a day-care case with no admission cannot be
  judged one way or the other.
* **Performed means it ran**, on a start and an end; a cancellation carries a reason
  and nothing else does.
* **A procedure that ran is the surgical-site-infection denominator**; a cancelled one
  opened no wound and is not.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

MONTH_START = datetime(2026, 11, 1, tzinfo=UTC)
MONTH_END = datetime(2026, 12, 1, tzinfo=UTC)


def _day(offset: float) -> datetime:
    return MONTH_START + timedelta(days=offset)


def _at(day: float, hour: int) -> datetime:
    return _day(day).replace(hour=hour)


# ------------------------------------------------------------------ the arithmetic
def test_minutes_are_summed_over_the_windows() -> None:
    from app.services.indicators import theatre_minutes

    assert theatre_minutes([(_at(1, 9), _at(1, 10)), (_at(2, 9), _at(2, 11))]) == 180


def test_an_inverted_window_contributes_nothing_rather_than_a_negative() -> None:
    from app.services.indicators import theatre_minutes

    # A data error must not subtract from the total and hide itself behind a smaller
    # figure that still looks like a measurement.
    assert theatre_minutes([(_at(1, 10), _at(1, 9)), (_at(2, 9), _at(2, 10))]) == 60


def test_utilisation_is_used_over_booked() -> None:
    from app.services.indicators import utilisation_rate

    assert utilisation_rate(120, 90) == 75.0


def test_utilisation_over_no_booked_time_is_unavailable_not_zero() -> None:
    from app.services.indicators import utilisation_rate

    assert utilisation_rate(0, 0) is None


def test_utilisation_can_read_above_a_hundred_when_the_list_overran() -> None:
    from app.services.indicators import utilisation_rate

    # Rounding an overrun to 100 would hide exactly the thing the figure is for.
    assert utilisation_rate(60, 75) == 125.0


def test_cancellation_rate_divides_by_the_cases_decided() -> None:
    from app.services.indicators import cancellation_rate

    assert cancellation_rate(8, 2) == 20.0


def test_cancellation_rate_with_nothing_decided_is_unavailable() -> None:
    from app.services.indicators import cancellation_rate

    assert cancellation_rate(0, 0) is None


# ------------------------------------------------------------------ return to theatre
def _case(admission: int | None, when: datetime):
    return (admission, when)


def test_a_second_operation_inside_the_window_is_a_return() -> None:
    from app.services.indicators import count_returns

    cases = [_case(7, _at(2, 9)), _case(7, _at(9, 9))]
    assert count_returns(cases, MONTH_START, MONTH_END) == 1


def test_a_second_operation_outside_the_window_is_not_a_return() -> None:
    from app.services.indicators import count_returns

    cases = [_case(7, _at(2, 9)), _case(7, _at(2, 9) + timedelta(days=31))]
    assert count_returns(cases, MONTH_START, MONTH_END) == 0


def test_a_second_operation_on_another_admission_is_not_a_return() -> None:
    from app.services.indicators import count_returns

    cases = [_case(7, _at(2, 9)), _case(8, _at(3, 9))]
    assert count_returns(cases, MONTH_START, MONTH_END) == 0


def test_three_operations_inside_the_window_are_two_returns() -> None:
    from app.services.indicators import count_returns

    cases = [_case(7, _at(2, 9)), _case(7, _at(5, 9)), _case(7, _at(8, 9))]
    assert count_returns(cases, MONTH_START, MONTH_END) == 2


def test_a_day_care_case_with_no_admission_is_not_judged_a_return() -> None:
    from app.services.indicators import count_returns

    # This product cannot know two unadmitted procedures are the same episode, so it
    # does not claim a return it cannot see.
    cases = [_case(None, _at(2, 9)), _case(None, _at(3, 9))]
    assert count_returns(cases, MONTH_START, MONTH_END) == 0


def test_a_return_is_counted_in_the_month_it_happened_not_the_first_operation() -> None:
    from app.services.indicators import count_returns

    first = datetime(2026, 10, 28, 9, tzinfo=UTC)
    cases = [_case(7, first), _case(7, _at(4, 9))]
    # The first operation is last month's work; the return is this month's.
    assert count_returns(cases, MONTH_START, MONTH_END) == 1


def test_a_return_against_last_months_operation_is_still_counted_this_month() -> None:
    from app.services.indicators import count_returns

    cases = [_case(7, _day(-2)), _case(7, _at(3, 9))]
    assert count_returns(cases, MONTH_START, MONTH_END) == 1


def test_a_second_operation_more_than_thirty_days_after_the_first_is_not_a_return() -> None:
    from app.services.indicators import count_returns

    # September's operation, November's operation on the same admission: 39 days
    # apart, so it is a new procedure and not a return. The window is the rule.
    cases = [_case(7, datetime(2026, 9, 25, 9, tzinfo=UTC)), _case(7, _at(3, 9))]
    assert count_returns(cases, MONTH_START, MONTH_END) == 0


# ------------------------------------------------------------------ against a database
def _scenario(seed=None):
    """Run one async scenario against an in-memory database and return its result."""

    def run(callback):
        import app.models  # noqa: F401
        from app.models.base import Base
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        async def scenario():
            engine = create_async_engine("sqlite+aiosqlite:///:memory:")
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            async with factory() as session:
                if seed is not None:
                    await seed(session)
                value = await callback(session)
            await engine.dispose()
            return value

        return asyncio.run(scenario())

    return run


def _case_row(**overrides):
    from app.models.theatre_case import TheatreCase

    fields = {
        "patient_id": 1,
        "admission_id": None,
        "theatre": "Theatre 1",
        "procedure": "Incision and drainage",
        "scheduled_start": _at(2, 9),
        "scheduled_end": _at(2, 10),
        "actual_start": None,
        "actual_end": None,
        "status": "scheduled",
        "cancellation_reason": None,
    }
    fields.update(overrides)
    return TheatreCase(**fields)


async def _seed_month(session) -> None:
    """One case that ran to its slot, one overrun, one cancelled, one still booked.

    Booked minutes: 60 + 60 + 60 + 60 = 240. Used minutes: 60 + 90 = 150.
    Decided: 2 performed + 1 cancelled = 3.
    """

    session.add_all(
        [
            _case_row(
                status="performed",
                actual_start=_at(2, 9),
                actual_end=_at(2, 10),
            ),
            _case_row(
                scheduled_start=_at(3, 9),
                scheduled_end=_at(3, 10),
                actual_start=_at(3, 9),
                actual_end=_at(3, 10) + timedelta(minutes=30),
                status="performed",
            ),
            _case_row(
                scheduled_start=_at(4, 9),
                scheduled_end=_at(4, 10),
                status="cancelled",
                cancellation_reason="patient",
            ),
            _case_row(
                scheduled_start=_at(20, 9),
                scheduled_end=_at(20, 10),
                status="scheduled",
            ),
        ]
    )
    await session.commit()


async def _seed_returns(session) -> None:
    """Two operations on admission 7 - the second is a return - and one day-care case."""

    session.add_all(
        [
            _case_row(
                admission_id=7,
                status="performed",
                actual_start=_at(2, 9),
                actual_end=_at(2, 10),
            ),
            _case_row(
                admission_id=7,
                status="performed",
                scheduled_start=_at(6, 9),
                scheduled_end=_at(6, 10),
                actual_start=_at(6, 9),
                actual_end=_at(6, 10),
            ),
            _case_row(
                status="performed",
                scheduled_start=_at(7, 9),
                scheduled_end=_at(7, 10),
                actual_start=_at(7, 9),
                actual_end=_at(7, 10),
            ),
        ]
    )
    await session.commit()


def test_against_a_database_the_procedures_that_ran_are_counted() -> None:
    from app.services.indicators import theatre_cases

    run = _scenario(_seed_month)
    assert run(lambda s: theatre_cases(s, MONTH_START, MONTH_END)) == 2


def test_against_a_database_a_cancelled_case_is_not_a_procedure() -> None:
    from app.services.indicators import theatre_cases

    # The count is the surgical-site-infection denominator; a cancelled case opened
    # no wound. Deleting the `status == "performed"` filter from `theatre_cases` does
    # NOT turn this test red, and that is recorded rather than hidden: a row that is
    # not performed cannot carry an actual start (the `performed_has_actuals` check
    # forbids it), so the period filter on `actual_start` already excludes it. The
    # status filter is redundant here, not wrong.
    run = _scenario(_seed_month)
    assert run(lambda s: theatre_cases(s, MONTH_START, MONTH_END)) == 2


def test_against_a_database_utilisation_reads_booked_against_used_minutes() -> None:
    from app.services.indicators import theatre_utilisation

    run = _scenario(_seed_month)
    # 150 used of 240 booked.
    assert run(lambda s: theatre_utilisation(s, MONTH_START, MONTH_END)) == 62.5


def test_against_a_database_an_empty_month_reports_no_utilisation() -> None:
    from app.services.indicators import theatre_utilisation

    run = _scenario()
    assert run(lambda s: theatre_utilisation(s, MONTH_START, MONTH_END)) is None


def test_against_a_database_cancellations_are_counted() -> None:
    from app.services.indicators import theatre_cancellations

    run = _scenario(_seed_month)
    assert run(lambda s: theatre_cancellations(s, MONTH_START, MONTH_END)) == 1


def test_against_a_database_the_cancellation_rate_excludes_undecided_bookings() -> None:
    from app.services.indicators import theatre_cancellation_rate

    run = _scenario(_seed_month)
    # One cancelled of three decided; the case still booked is not in the denominator.
    assert run(lambda s: theatre_cancellation_rate(s, MONTH_START, MONTH_END)) == 33.33


def test_against_a_database_a_case_booked_last_month_is_not_this_months_decision() -> None:
    from app.services.indicators import theatre_cancellation_rate, theatre_cancellations

    async def seed_last_month(session) -> None:
        await _seed_month(session)
        # A case booked and cancelled in October is October's cancellation.
        session.add(
            _case_row(
                scheduled_start=datetime(2026, 10, 20, 9, tzinfo=UTC),
                scheduled_end=datetime(2026, 10, 20, 10, tzinfo=UTC),
                status="cancelled",
                cancellation_reason="surgeon",
            )
        )
        await session.commit()

    run = _scenario(seed_last_month)
    assert run(lambda s: theatre_cancellations(s, MONTH_START, MONTH_END)) == 1
    assert run(lambda s: theatre_cancellation_rate(s, MONTH_START, MONTH_END)) == 33.33


def test_against_a_database_only_future_bookings_report_no_cancellation_rate() -> None:
    from app.services.indicators import theatre_cancellation_rate

    async def seed_future(session) -> None:
        session.add(_case_row(scheduled_start=_at(20, 9), scheduled_end=_at(20, 10)))
        await session.commit()

    run = _scenario(seed_future)
    assert run(lambda s: theatre_cancellation_rate(s, MONTH_START, MONTH_END)) is None


def test_against_a_database_the_return_to_theatre_is_read_from_the_list() -> None:
    from app.services.indicators import return_to_theatre

    run = _scenario(_seed_returns)
    assert run(lambda s: return_to_theatre(s, MONTH_START, MONTH_END)) == 1


def test_against_a_database_the_return_rate_divides_by_the_procedures_that_ran() -> None:
    from app.services.indicators import return_to_theatre_rate

    run = _scenario(_seed_returns)
    # One return over three procedures.
    assert run(lambda s: return_to_theatre_rate(s, MONTH_START, MONTH_END)) == 33.33


def test_against_a_database_a_month_with_no_procedures_reports_no_return_rate() -> None:
    from app.services.indicators import return_to_theatre_rate

    run = _scenario()
    assert run(lambda s: return_to_theatre_rate(s, MONTH_START, MONTH_END)) is None


def test_against_a_database_every_theatre_indicator_is_declared_and_computable() -> None:
    from app.core.indicators import BY_CODE
    from app.services.indicators import COMPUTERS

    for code in (
        "theatre_cases",
        "theatre_utilisation",
        "theatre_cancellations",
        "theatre_cancellation_rate",
        "return_to_theatre",
        "return_to_theatre_rate",
    ):
        assert code in BY_CODE
        assert code in COMPUTERS


# ------------------------------------------------------------------ the database rules
def _insert_rejected(**overrides) -> str:
    """Try to insert one theatre case and return the error the database raised."""

    async def scenario() -> str:
        import app.models  # noqa: F401
        from app.models.base import Base
        from sqlalchemy.exc import IntegrityError
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            session.add(_case_row(**overrides))
            try:
                await session.commit()
            except IntegrityError as error:
                await session.rollback()
                await engine.dispose()
                return str(error.orig)
        await engine.dispose()
        return ""

    return asyncio.run(scenario())


def test_the_database_accepts_a_well_formed_booking() -> None:
    # The control: if this row were refused, every refusal below would pass for the
    # wrong reason.
    assert _insert_rejected() == ""


def test_the_database_refuses_a_performed_case_with_no_actual_times() -> None:
    error = _insert_rejected(status="performed")
    assert error, "the database accepted 'performed' on a case that never ran"


def test_the_database_refuses_actual_times_on_a_case_that_has_not_run() -> None:
    error = _insert_rejected(actual_start=_at(2, 9), actual_end=_at(2, 10))
    assert error, "the database accepted actual times on a scheduled case"


def test_the_database_refuses_a_cancellation_with_no_reason() -> None:
    error = _insert_rejected(status="cancelled")
    assert error, "the database accepted a cancellation nobody explained"


def test_the_database_refuses_a_cancellation_reason_on_a_performed_case() -> None:
    error = _insert_rejected(
        status="performed",
        actual_start=_at(2, 9),
        actual_end=_at(2, 10),
        cancellation_reason="patient",
    )
    assert error, "the database accepted a cancellation reason on a case that ran"


def test_the_database_refuses_a_booking_that_ends_before_it_starts() -> None:
    error = _insert_rejected(scheduled_end=_at(2, 8))
    assert error, "the database accepted a slot that ends before it starts"


def test_the_database_refuses_an_operation_that_ended_before_it_started() -> None:
    error = _insert_rejected(
        status="performed",
        actual_start=_at(2, 10),
        actual_end=_at(2, 9),
    )
    assert error, "the database accepted an operation that ended before it started"


def test_the_database_refuses_an_unknown_status() -> None:
    error = _insert_rejected(status="postponed")
    assert error, "the database accepted a status nobody declared"


def test_the_database_refuses_an_unknown_cancellation_reason() -> None:
    error = _insert_rejected(status="cancelled", cancellation_reason="vibes")
    assert error, "the database accepted a cancellation reason nobody declared"


# ------------------------------------------------------------------ the migration
def test_the_migration_is_the_new_head() -> None:
    import importlib.util
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0052_theatre_list.py"
    )
    spec = importlib.util.spec_from_file_location("migration_0052", path)
    assert spec and spec.loader
    namespace = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(namespace)
    assert namespace.revision == "0052_theatre_list"
    assert namespace.down_revision == "0051_feedback_register"


# ------------------------------------------------------------------ the spine
def test_the_spine_carries_the_six_theatre_indicators() -> None:
    from app.core.indicators import BY_CODE, INDICATORS

    assert len(INDICATORS) == 43  # B127 added ssi_rate
    for code in (
        "theatre_cases",
        "theatre_utilisation",
        "theatre_cancellations",
        "theatre_cancellation_rate",
        "return_to_theatre",
        "return_to_theatre_rate",
    ):
        assert code in BY_CODE
        assert BY_CODE[code].numerator
        assert BY_CODE[code].denominator


def test_the_theatre_group_is_declared_for_the_first_time() -> None:
    from app.core.indicators import GROUPS

    assert ("theatre", "Theatre") in GROUPS


def test_psq3_now_serves_the_utilisation_family_and_return_to_theatre() -> None:
    from app.core.psq3 import PSQ3_FAMILIES

    utilisation = next(f for f in PSQ3_FAMILIES if f.code == "utilisation")
    assert "theatre_utilisation" in utilisation.served_by
    assert "theatre_cancellation_rate" in utilisation.served_by
    # Not fully reportable: booked minutes are not the theatre's opening hours, and
    # this product keeps no session calendar to say what those were.
    assert utilisation.data_held is False
    assert utilisation.missing_data

    outcomes = next(f for f in PSQ3_FAMILIES if f.code == "outcomes")
    assert "return_to_theatre" in outcomes.served_by
    assert outcomes.data_held is True


def test_psq3_coverage_reports_the_new_numbers() -> None:
    from app.core.psq3 import coverage

    report = coverage()
    assert "theatre_cases" in report["indicators_live"]
    assert "return_to_theatre_rate" in report["indicators_live"]
    # Eight families are now fully reportable: outcomes joined when return to theatre
    # gained a theatre list behind it.
    # Eight when the theatre list landed; B127's `ssi` site made infection the ninth.
    assert report["families_fully_reportable"] == 9
