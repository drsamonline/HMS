"""Gate tests for batch B134: a report schedule's run history survives a restart.

B132 made the NCH return schedulable and B133 fixed the monthly step; the last
advance gave a failed run a Retry that compares the new run with the one it
replaced.  What was still true on ``main`` was that the run history lived in
``ReportSchedulerService._runs`` — a dict on the process.  The first restart
erased every recorded run: the History screen read "Never run" again and the
retry's ``compareRetry`` had nothing to compare against, so a standing fault
read as a new one and a fixed one read as a first run.

The runs now persist in the existing ``SystemSetting`` table under
``report_runs:<id>`` (a JSON list, bounded to ``MAX_RUN_HISTORY``) beside the
job's own ``report_schedule:<id>`` row — no schema migration.

Each test below is one thing the in-process dict could not do:

* a **fresh service instance** (the restart) reads the runs the old one fired;
* ``list_jobs()`` shows the same ``last_run`` after the restart;
* a **failed** run survives too — it is the row the Retry button hangs on;
* the history stays **bounded** at ``MAX_RUN_HISTORY`` and keeps the newest;
* deleting a job deletes its history row with it;
* a corrupt history row reads as no history instead of breaking the screen.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

from sqlalchemy import select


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


MONTH_END = datetime(2026, 12, 1, 4, 0, tzinfo=UTC)


def _good_job(service, session):
    return service.create_job(
        session,
        name="NCH return — November",
        envelope_type="nch_return_print",
        request_params={"period_start": "2026-11-01", "period_end": "2026-12-01"},
        cadence="monthly",
    )


def _bad_job(service, session):
    return service.create_job(
        session,
        name="NCH return — typo",
        envelope_type="nch_return_print",
        request_params={"period_start": "November", "period_end": "2026-12-01"},
        cadence="monthly",
    )


# ------------------------------------------------------------ the restart
def test_a_restart_keeps_the_run_history(tmp_path, monkeypatch) -> None:
    """The defect B134 closes: a fresh service instance read an empty history."""
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session):
        first = ReportSchedulerService()
        job = await _good_job(first, session)
        await first.fire_job(session, job["id"], now=MONTH_END)
        await first.fire_job(session, job["id"], now=datetime(2027, 1, 1, 4, 0, tzinfo=UTC))

        # The restart: a brand-new service object, as the process has after a restart.
        second = ReportSchedulerService()
        return job, await second.job_runs(session, job["id"])

    job, history = _scenario(walk)()
    assert [run["status"] for run in history] == ["success", "success"]
    assert [run["fired_at"] for run in history] == [
        MONTH_END.isoformat(),
        datetime(2027, 1, 1, 4, 0, tzinfo=UTC).isoformat(),
    ]
    assert history[-1]["artifact"].endswith(".pdf")
    assert history[0]["artifact"] != history[-1]["artifact"]


def test_the_listing_shows_the_same_last_run_after_a_restart(tmp_path, monkeypatch) -> None:
    """``last_run`` on the job list is read from the same persisted history."""
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session):
        first = ReportSchedulerService()
        job = await _good_job(first, session)
        fired = await first.fire_job(session, job["id"], now=MONTH_END)
        listed = await ReportSchedulerService().list_jobs(session)
        return fired, listed[0]["last_run"]

    fired, last_run = _scenario(walk)()
    assert last_run == [fired]


def test_a_failed_run_survives_the_restart_too(tmp_path, monkeypatch) -> None:
    """The row the Retry button hangs on is the failed one — it must persist."""
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session):
        first = ReportSchedulerService()
        job = await _bad_job(first, session)
        run = await first.fire_job(session, job["id"], now=MONTH_END)
        return run, await ReportSchedulerService().job_runs(session, job["id"])

    run, history = _scenario(walk)()
    assert run["status"] == "failed"
    assert history == [run]
    assert "period_start is not an ISO date" in history[-1]["error"]


# ------------------------------------------------------------- the bound
def test_the_history_is_bounded_and_keeps_the_newest(tmp_path, monkeypatch) -> None:
    """MAX_RUN_HISTORY was the in-process cap; the persisted list keeps the same one."""
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import MAX_RUN_HISTORY, ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session):
        service = ReportSchedulerService()
        job = await _bad_job(service, session)
        for i in range(MAX_RUN_HISTORY + 2):
            await service.fire_job(
                session, job["id"], now=datetime(2026, 12, 1, 4, i, tzinfo=UTC)
            )
        return await ReportSchedulerService().job_runs(session, job["id"])

    history = _scenario(walk)()
    assert len(history) == MAX_RUN_HISTORY
    # The two oldest fires were dropped, the newest is still last.
    assert history[0]["fired_at"] == datetime(2026, 12, 1, 4, 2, tzinfo=UTC).isoformat()
    assert history[-1]["fired_at"] == datetime(
        2026, 12, 1, 4, MAX_RUN_HISTORY + 1, tzinfo=UTC
    ).isoformat()


# ------------------------------------------------------- the row's own life
def test_deleting_a_job_deletes_its_history_row(tmp_path, monkeypatch) -> None:
    from app.models.system_setting import SystemSetting
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session):
        service = ReportSchedulerService()
        job = await _bad_job(service, session)
        await service.fire_job(session, job["id"], now=MONTH_END)
        await service.delete_job(session, job["id"])
        rows = (
            await session.execute(
                select(SystemSetting).where(
                    SystemSetting.setting_key.like("report_runs:%")
                )
            )
        ).scalars().all()
        return await service.job_runs(session, job["id"]), rows

    history, rows = _scenario(walk)()
    assert history == []
    assert rows == []


def test_a_corrupt_history_row_reads_as_no_history(tmp_path, monkeypatch) -> None:
    """A history that cannot be read must not break the schedule list or the screen."""
    from app.models.system_setting import SystemSetting
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session):
        service = ReportSchedulerService()
        job = await _good_job(service, session)
        session.add(
            SystemSetting(
                setting_key=f"report_runs:{job['id']}",
                setting_value="not json at all",
                setting_type="json",
                description="corrupt on purpose",
                is_editable=False,
            )
        )
        await session.commit()
        return await service.job_runs(session, job["id"]), await service.list_jobs(session)

    history, jobs = _scenario(walk)()
    assert history == []
    assert jobs[0]["last_run"] is None


def test_a_history_row_that_is_not_a_list_is_ignored() -> None:
    from app.services.report_scheduler import parse_runs

    assert parse_runs(json.dumps({"not": "a list"})) == []
    assert parse_runs(json.dumps([{"status": "success"}, "junk", 3])) == [
        {"status": "success"}
    ]
    assert parse_runs(None) == []


def test_the_in_process_dict_is_gone() -> None:
    """The mutation this batch removes: a fresh instance used to hold its own dict."""
    from app.services.report_scheduler import ReportSchedulerService

    assert not hasattr(ReportSchedulerService(), "_runs")
