"""Gate tests for batch B135: the schedule list reads jobs and runs in ONE query.

``list_jobs()`` answers the Scheduled-reports table: every job, and for each the
``last_run`` slice of its persisted history (B134 moved that history into
``SystemSetting`` under ``report_runs:<id>``).  It read the job rows with one
SELECT and then every run row with a second — two round trips to learn what one
table already holds, because both keys live in ``SystemSetting`` and their
prefixes tell them apart.

Now one SELECT over the two prefixes returns the lot.  These tests pin that:

* the statement count of ``list_jobs()`` is **1**, whatever the number of jobs;
* the answer is unchanged — each job still carries the **last** run of its own
  history, the jobs come back in key order, and a job with no history reads
  ``last_run`` = None;
* a run row whose job is gone (or whose id cannot be read) is ignored rather
  than crashing the list, and a corrupt history row reads as no history;
* a ``SystemSetting`` row under neither prefix is not read at all.

The statement count is the whole point: a query you cannot count is a query you
cannot claim to have removed.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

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
    """A list that every executed statement (with its bound params) is appended to."""

    seen: list[tuple[str, object]] = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _record(conn, cursor, statement, params, context, executemany):  # noqa: ANN001
        seen.append((statement, params))

    return seen


NOW = datetime(2026, 12, 27, 0, 30, tzinfo=UTC)
LATER = NOW + timedelta(days=1)


def _job(service, session, name: str):
    return service.create_job(
        session,
        name=name,
        envelope_type="nch_return_print",
        request_params={"period_start": "2026-11-01", "period_end": "2026-12-01"},
        cadence="monthly",
    )


def _run(job_id: int, when: datetime, *, status: str = "success", **extra) -> dict:
    run = {"job_id": job_id, "fired_at": when.isoformat(), "status": status}
    run.update(extra)
    return run


# ------------------------------------------------------------------ the count
def test_the_list_is_one_statement_whatever_the_number_of_jobs(tmp_path, monkeypatch) -> None:
    """Two jobs, two histories, one SELECT — the second round trip is gone."""
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session, engine):
        service = ReportSchedulerService()
        first = await _job(service, session, "NCH return — November")
        second = await _job(service, session, "NCH return — October")
        for job in (first, second):
            await service.fire_job(session, job["id"], now=NOW)
            await service.fire_job(session, job["id"], now=LATER)
        seen = _count_statements(engine)
        listed = await service.list_jobs(session)
        return seen, listed

    seen, listed = _scenario(walk)()
    assert len(listed) == 2
    assert len(seen) == 1, f"list_jobs() ran {len(seen)} statements: {[s for s, _ in seen]}"
    statement, params = seen[0]
    assert statement.lstrip().upper().startswith("SELECT")
    bound = [str(value) for value in (params or [])]
    assert "report_schedule:%" in bound and "report_runs:%" in bound, bound


def test_the_list_is_still_one_statement_when_there_is_no_job(tmp_path, monkeypatch) -> None:
    """An empty table is one statement too — the job query is not skipped by a shortcut."""
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session, engine):
        service = ReportSchedulerService()
        seen = _count_statements(engine)
        listed = await service.list_jobs(session)
        return seen, listed

    seen, listed = _scenario(walk)()
    assert listed == []
    assert len(seen) == 1, f"list_jobs() ran {len(seen)} statements: {[s for s, _ in seen]}"


# ----------------------------------------------------------------- the answer
def test_each_job_still_carries_the_last_run_of_its_own_history(tmp_path, monkeypatch) -> None:
    """One query, the same answer: last run of THIS job, jobs in key order."""
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session, engine):
        service = ReportSchedulerService()
        first = await _job(service, session, "NCH return — November")
        second = await _job(service, session, "NCH return — October")
        await service.fire_job(session, first["id"], now=NOW)
        await service.fire_job(session, first["id"], now=LATER)
        await service.fire_job(session, second["id"], now=NOW.replace(day=20))
        return await service.list_jobs(session)

    listed = _scenario(walk)()
    assert [job["name"] for job in listed] == ["NCH return — November", "NCH return — October"]
    assert listed[0]["last_run"][0]["fired_at"] == LATER.isoformat()
    assert listed[1]["last_run"][0]["fired_at"] == NOW.replace(day=20).isoformat()
    assert listed[0]["last_run"] != listed[1]["last_run"]


def test_a_job_with_no_history_reads_last_run_none(tmp_path, monkeypatch) -> None:
    """The slice of an absent list is None, not a crash and not the neighbour's run."""
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session, engine):
        service = ReportSchedulerService()
        fired = await _job(service, session, "Fired")
        await _job(service, session, "Never fired")
        await service.fire_job(session, fired["id"], now=NOW)
        return await service.list_jobs(session)

    listed = _scenario(walk)()
    assert listed[0]["last_run"][0]["status"] == "success"
    assert listed[1]["last_run"] is None


# --------------------------------------------------------------- the odd rows
def test_a_history_row_for_a_deleted_job_is_ignored(tmp_path, monkeypatch) -> None:
    """An orphan run row must not appear as a job and must not break the list."""
    from app.models.system_setting import SystemSetting
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session, engine):
        service = ReportSchedulerService()
        await _job(service, session, "NCH return — November")
        session.add(
            SystemSetting(
                setting_key="report_runs:99",
                setting_value=json.dumps([_run(99, NOW)]),
                setting_type="json",
                description="orphan",
                is_editable=False,
            )
        )
        await session.commit()
        return await service.list_jobs(session)

    listed = _scenario(walk)()
    assert [job["id"] for job in listed] == [1]
    assert listed[0]["last_run"] is None


def test_a_history_key_that_is_not_an_id_is_ignored(tmp_path, monkeypatch) -> None:
    """``report_runs:abc`` is a key the int() must drop, not a ValueError through the list."""
    from app.models.system_setting import SystemSetting
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session, engine):
        service = ReportSchedulerService()
        await _job(service, session, "NCH return — November")
        session.add(
            SystemSetting(
                setting_key="report_runs:abc",
                setting_value=json.dumps([_run(1, NOW)]),
                setting_type="json",
                description="bad key",
                is_editable=False,
            )
        )
        await session.commit()
        return await service.list_jobs(session)

    listed = _scenario(walk)()
    assert len(listed) == 1
    assert listed[0]["last_run"] is None


def test_a_corrupt_history_row_reads_as_no_history(tmp_path, monkeypatch) -> None:
    """The one query returns the row; ``parse_runs`` is still what decides it is unreadable."""
    from app.models.system_setting import SystemSetting
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session, engine):
        service = ReportSchedulerService()
        job = await _job(service, session, "NCH return — November")
        session.add(
            SystemSetting(
                setting_key=f"report_runs:{job['id']}",
                setting_value="{not json",
                setting_type="json",
                description="corrupt",
                is_editable=False,
            )
        )
        await session.commit()
        return await service.list_jobs(session)

    listed = _scenario(walk)()
    assert listed[0]["last_run"] is None


def test_a_setting_under_neither_prefix_is_not_read(tmp_path, monkeypatch) -> None:
    """The wider query is bounded by its two prefixes — another setting cannot leak in."""
    from app.models.system_setting import SystemSetting
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def walk(session, engine):
        service = ReportSchedulerService()
        await _job(service, session, "NCH return — November")
        session.add(
            SystemSetting(
                setting_key="report_schedule_backup:1",
                setting_value=json.dumps({"id": 7, "name": "not a schedule"}),
                setting_type="json",
                description="unrelated",
                is_editable=False,
            )
        )
        await session.commit()
        return await service.list_jobs(session)

    listed = _scenario(walk)()
    assert [job["name"] for job in listed] == ["NCH return — November"]
