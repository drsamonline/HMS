"""Gate tests for batch B136: the schedule list row carries the failure streak.

B131 gave the screen a History panel whose verdict could tell a one-off failure
from a standing one, but the verdict lived behind a click.  The table row showed
the last run alone, so a job that had failed fifty times in a row read exactly
like one that failed once.  ``list_jobs()`` already reads each job's whole run
history in ONE query (B135) and then threw all but the last run away.

Now the tail of that history is counted into ``failure_streak`` — consecutive
non-success runs, newest first — and carried on every listed job so the row can
say ``failed 3 runs in a row`` without opening anything.

These tests pin:

* ``failure_streak()`` is pure: the tail only, a success ends it, a run whose
  status is not ``success`` counts (the rule ``summariseRuns()`` uses);
* ``list_jobs()`` carries the streak on each job, and the answer is still ONE
  statement — the count is taken from the runs the list already read;
* a job with no history, or a corrupt history row, reads a streak of 0;
* ``ReportScheduleRead`` exposes the field, so the API response cannot drop it.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

from app.services.report_scheduler import failure_streak
from sqlalchemy import event


def _scenario(callback):
    """Run one async scenario against an in-memory database, counting its SQL."""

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
                value = await callback(session, engine)
            await engine.dispose()
            return value

        return asyncio.run(scenario())

    return run


def _count_statements(engine):
    seen: list[tuple[str, object]] = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _record(conn, cursor, statement, params, context, executemany):  # noqa: ANN001
        seen.append((statement, params))

    return seen


NOW = datetime(2026, 12, 28, 0, 30, tzinfo=UTC)


def _good_job(service, session, name: str = "NCH return — November"):
    return service.create_job(
        session,
        name=name,
        envelope_type="nch_return_print",
        request_params={"period_start": "2026-11-01", "period_end": "2026-12-01"},
        cadence="monthly",
    )


def _bad_job(service, session, name: str = "NCH return — typo"):
    return service.create_job(
        session,
        name=name,
        envelope_type="nch_return_print",
        request_params={"period_start": "November", "period_end": "2026-12-01"},
        cadence="monthly",
    )


# ----------------------------------------------------------- the pure helper
def test_no_runs_is_no_streak() -> None:
    assert failure_streak([]) == 0


def test_a_filed_run_ends_the_streak() -> None:
    assert failure_streak([{"status": "success"}]) == 0
    assert failure_streak([{"status": "failed"}, {"status": "success"}]) == 0


def test_only_the_tail_counts() -> None:
    runs = [
        {"status": "failed"},
        {"status": "failed"},
        {"status": "success"},
        {"status": "failed"},
    ]
    assert failure_streak(runs) == 1


def test_a_standing_failure_names_its_length() -> None:
    runs = [{"status": "success"}] + [{"status": "failed"}] * 3
    assert failure_streak(runs) == 3


def test_a_run_with_no_status_counts_as_a_failure() -> None:
    """The same rule ``summariseRuns()`` uses: anything but ``success`` failed."""
    assert failure_streak([{"fired_at": "2026-12-28T00:30:00Z"}]) == 1


def test_a_failure_at_the_head_only_is_not_a_streak() -> None:
    runs = [{"status": "failed"}, {"status": "success"}, {"status": "success"}]
    assert failure_streak(runs) == 0


# ------------------------------------------------------------ the list answer
def test_the_list_carries_the_streak_of_each_job(tmp_path, monkeypatch) -> None:
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session, engine):
        service = ReportSchedulerService()
        good = await _good_job(service, session)
        bad = await _bad_job(service, session)
        await service.fire_job(session, good["id"], now=NOW)
        for step in range(3):
            await service.fire_job(session, bad["id"], now=NOW + timedelta(days=step))
        listed = await service.list_jobs(session)
        return {job["name"]: job["failure_streak"] for job in listed}

    streaks = _scenario(walk)()
    assert streaks == {"NCH return — November": 0, "NCH return — typo": 3}


def test_the_streak_is_taken_from_the_runs_the_list_already_read(tmp_path, monkeypatch) -> None:
    """Still ONE statement: the streak is counted from the rows the list holds."""
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session, engine):
        service = ReportSchedulerService()
        bad = await _bad_job(service, session)
        for step in range(2):
            await service.fire_job(session, bad["id"], now=NOW + timedelta(days=step))
        seen = _count_statements(engine)
        listed = await service.list_jobs(session)
        return seen, listed

    seen, listed = _scenario(walk)()
    assert listed[0]["failure_streak"] == 2
    assert len(seen) == 1, f"list_jobs() ran {len(seen)} statements: {[s for s, _ in seen]}"


def test_a_job_with_no_history_reads_no_streak(tmp_path, monkeypatch) -> None:
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session, engine):
        service = ReportSchedulerService()
        await _good_job(service, session)
        return await service.list_jobs(session)

    listed = _scenario(walk)()
    assert listed[0]["last_run"] is None
    assert listed[0]["failure_streak"] == 0


def test_a_corrupt_history_row_reads_no_streak(tmp_path, monkeypatch) -> None:
    from app.models.system_setting import SystemSetting
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session, engine):
        service = ReportSchedulerService()
        job = await _good_job(service, session)
        session.add(
            SystemSetting(
                setting_key=f"report_runs:{job['id']}",
                setting_value="not json at all",
                setting_type="json",
                description="corrupt history",
                is_editable=False,
            )
        )
        await session.commit()
        return await service.list_jobs(session)

    listed = _scenario(walk)()
    assert listed[0]["failure_streak"] == 0


# ---------------------------------------------------------------- the schema
def test_the_api_schema_exposes_the_streak() -> None:
    """The route is ``response_model=list[ReportScheduleRead]``; a field it does
    not declare is a field the API response silently drops."""
    from app.schemas.report_pdf import ReportScheduleRead

    job = {
        "id": 1,
        "name": "NCH return",
        "envelope_type": "nch_return_print",
        "request_params": {},
        "cadence": "monthly",
        "enabled": True,
        "created_at": NOW.isoformat(),
        "next_run_at": NOW.isoformat(),
        "last_run": None,
        "failure_streak": 4,
    }
    assert ReportScheduleRead.model_validate(job).failure_streak == 4


def test_the_schema_defaults_the_streak_when_it_is_absent() -> None:
    from app.schemas.report_pdf import ReportScheduleRead

    job = {
        "id": 1,
        "name": "NCH return",
        "envelope_type": "nch_return_print",
        "request_params": {},
        "cadence": "monthly",
        "enabled": True,
        "created_at": NOW.isoformat(),
        "next_run_at": NOW.isoformat(),
    }
    assert ReportScheduleRead.model_validate(job).failure_streak == 0


def test_the_listed_job_validates_as_the_response_model(tmp_path, monkeypatch) -> None:
    """The real answer of ``list_jobs()`` must be a valid ``ReportScheduleRead``."""
    from app.schemas.report_pdf import ReportScheduleRead
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session, engine):
        service = ReportSchedulerService()
        bad = await _bad_job(service, session)
        await service.fire_job(session, bad["id"], now=NOW)
        return await service.list_jobs(session)

    listed = _scenario(walk)()
    read = ReportScheduleRead.model_validate(listed[0])
    assert read.failure_streak == 1
    assert json.dumps(read.model_dump(), default=str)
