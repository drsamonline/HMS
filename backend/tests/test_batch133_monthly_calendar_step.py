"""Gate tests for batch B133: a monthly schedule steps by the calendar, not by 30 days.

B132 made the NCH return schedulable. What was still true on `main` was that the schedule
it fired on was arithmetic: ``_advance`` moved every cadence by a fixed ``timedelta``, and
the monthly one was ``timedelta(days=30)``. A job created on the 1st therefore walked
**1 Jan -> 31 Jan -> 2 Mar**, and the one return a homoeopathy hospital must file monthly
was filed for a period that had drifted off the month it was created for. The further the
job runs the worse it gets: after a year it is eleven days out.

Three things this batch decides, and each is visible in a test:

* **A monthly job keeps its day of the month.** The day is captured once, when the job is
  created (``anchor_day``), and every step returns to it — so 1 Jan goes to 1 Feb, not to
  31 Jan.
* **A short month clamps, and the month after returns to the anchor.** A job on the 31st
  files on 28 (or 29) February, and on 31 March. Clamping without the anchor would leave
  it on the 28th for the rest of its life, which is the same drift one month smaller.
* **The time of day does not move.** A job at 06:30 fires at 06:30, not at 06:30 and then
  at whatever 30 days of arithmetic produced.

Daily and weekly are unchanged, and a test says so, because a change to the shared
``_advance`` is exactly where the other two cadences would break quietly.

WHY THE BEHAVIOUR TEST WALKS TWELVE FIRES. The unit tests prove the step; only walking a
real job through ``fire_job`` twelve times proves that the value the scheduler *persists*
is the calendar one — the anchor is written into the stored JSON, and a step that is right
in memory and absent from the row would still drift in production.
"""

from __future__ import annotations

import asyncio
import calendar
from datetime import UTC, datetime, timedelta


def _scenario(callback):
    """Run one async scenario against an in-memory database and return its result."""

    def run():
        import app.models  # noqa: F401
        from app.models.base import Base
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        async def scenario():
            engine = create_async_engine("sqlite+aiosqlite:///:memory:")
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            async with factory() as session:
                value = await callback(session)
            await engine.dispose()
            return value

        return asyncio.run(scenario())

    return run


def _advance(cadence: str, from_dt: datetime, *, anchor_day: int | None = None) -> datetime:
    from app.services.report_scheduler import ReportSchedulerService

    job: dict[str, object] = {"cadence": cadence}
    if anchor_day is not None:
        job["anchor_day"] = anchor_day
    return datetime.fromisoformat(ReportSchedulerService()._advance(job, from_dt))


# ------------------------------------------------------------------ the step itself
def test_a_monthly_step_keeps_the_day_of_month() -> None:
    """The defect B133 closes: 1 Jan must become 1 Feb, not 31 Jan."""
    assert _advance("monthly", datetime(2026, 1, 1, tzinfo=UTC)).date() == datetime(
        2026, 2, 1, tzinfo=UTC
    ).date()


def test_twelve_monthly_steps_never_walk_off_the_first() -> None:
    """A year of fires, and every one of them lands on the day the job was created on."""
    from app.services.report_scheduler import _add_one_calendar_month

    moment = datetime(2026, 1, 1, 3, 0, tzinfo=UTC)
    seen = []
    for _ in range(12):
        moment = _add_one_calendar_month(moment, 1)
        seen.append((moment.year, moment.month, moment.day))

    assert [d for _, _, d in seen] == [1] * 12
    assert [m for _, m, _ in seen] == [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 1]
    assert seen[0][0] == 2026 and seen[-1][0] == 2027


def test_a_short_month_clamps_and_the_next_month_returns_to_the_anchor() -> None:
    """31 Jan -> 28 Feb -> 31 Mar: clamped in February, back on the 31st in March."""
    from app.services.report_scheduler import _add_one_calendar_month

    jan = datetime(2026, 1, 31, 6, 30, tzinfo=UTC)
    feb = _add_one_calendar_month(jan, 31)
    mar = _add_one_calendar_month(feb, 31)

    assert feb.date() == datetime(2026, 2, 28, tzinfo=UTC).date()
    assert mar.date() == datetime(2026, 3, 31, tzinfo=UTC).date()


def test_a_leap_february_is_not_treated_as_twenty_eight_days() -> None:
    from app.services.report_scheduler import _add_one_calendar_month

    leap = _add_one_calendar_month(datetime(2028, 1, 31, tzinfo=UTC), 31)
    assert leap.date() == datetime(2028, 2, 29, tzinfo=UTC).date()


def test_the_step_crosses_a_year_boundary() -> None:
    assert _advance("monthly", datetime(2026, 12, 15, tzinfo=UTC), anchor_day=15).date() == datetime(
        2027, 1, 15, tzinfo=UTC
    ).date()


def test_the_time_of_day_is_the_jobs_own() -> None:
    stepped = _advance("monthly", datetime(2026, 1, 31, 6, 30, 15, tzinfo=UTC), anchor_day=31)
    assert (stepped.hour, stepped.minute, stepped.second) == (6, 30, 15)


def test_the_step_keeps_the_timestamp_aware() -> None:
    stepped = _advance("monthly", datetime(2026, 5, 31, 12, 0, tzinfo=UTC), anchor_day=31)
    assert stepped.tzinfo is not None
    assert stepped.utcoffset() == timedelta(0)


def test_a_job_with_no_anchor_is_anchored_on_its_own_day() -> None:
    """A schedule stored before B133 keeps the day it already holds, rather than moving."""
    jobless = _advance("monthly", datetime(2026, 3, 17, 9, 0, tzinfo=UTC))
    assert jobless.date() == datetime(2026, 4, 17, tzinfo=UTC).date()


def test_daily_and_weekly_are_unchanged() -> None:
    start = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    assert _advance("daily", start) == start + timedelta(days=1)
    assert _advance("weekly", start) == start + timedelta(days=7)


# ------------------------------------------------------------------ the persisted step
def test_twelve_real_fires_keep_the_return_on_the_first(tmp_path, monkeypatch) -> None:
    """The value the scheduler PERSISTS is the calendar one, not only the one in memory."""
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session):
        service = ReportSchedulerService()
        job = await service.create_job(
            session,
            name="NCH return — monthly",
            envelope_type="nch_return_print",
            request_params={"period_start": "2026-11-01", "period_end": "2026-12-01"},
            cadence="monthly",
        )
        stamp = datetime(2026, 1, 1, 4, 0, tzinfo=UTC)
        stored = []
        for _ in range(12):
            await service.fire_job(session, job["id"], now=stamp)
            rows = await service.list_jobs(session)
            current = rows[0]
            stamp = datetime.fromisoformat(current["next_run_at"])
            stored.append((stamp.year, stamp.month, stamp.day, current.get("anchor_day")))

        return job, stored

    job, stored = _scenario(walk)()
    assert job["cadence"] == "monthly"
    # The first fire is on the day the job was created; every fire after it keeps that
    # day, clamped to the month's own length.  The anchor is the day the job was
    # CREATED (today), so a job created on the 29th–31st lands on the last day of a
    # short month — the rule `_add_one_calendar_month()` has always had, and this
    # assertion used to say "the anchor day" flat, which only holds for anchors 1–28.
    anchor = job["anchor_day"]
    assert [d for _, _, d, _ in stored] == [
        min(anchor, calendar.monthrange(year, month)[1]) for year, month, _, _ in stored
    ]
    assert [m for _, m, _, _ in stored] == [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 1]
    assert all(anchor == job["anchor_day"] for _, _, _, anchor in stored)


def test_the_old_thirty_day_step_would_have_failed_this() -> None:
    """The mutation this batch removes, measured: 30 days from 1 Jan is not 1 Feb."""
    from app.services.report_scheduler import _add_one_calendar_month

    old = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=30)
    new = _add_one_calendar_month(datetime(2026, 1, 1, tzinfo=UTC), 1)
    assert old.date() != new.date()
    assert old.date() == datetime(2026, 1, 31, tzinfo=UTC).date()
    assert new.date() == datetime(2026, 2, 1, tzinfo=UTC).date()
