"""Gate tests for batch B132: the NCH return can be SCHEDULED, not only printed.

B131 gave the return a printable document. What was still true on `main` was that the
scheduler could not produce it: ``create_job`` accepted ``nch_return_print`` because the
kind is registered in ``ENVELOPE_KINDS``, and then the first fire answered

    scheduling not supported for envelope_type 'nch_return_print'

— a job that is accepted, stored, listed as enabled, and silently fails every month. The
one document a hospital must file was the one document it could not have produced on a
schedule, and nothing said so until the run history was read.

Two things this batch decides, and both are conventions the rest of the API already uses:

* **The period bounds are ISO dates with an EXCLUSIVE end**, exactly as
  ``GET /indicators`` and ``GET /indicators/nch-return/pdf`` take them, so a scheduled job
  and the screen it was copied from cannot disagree by a day.
* **With no bounds the job files the last complete calendar month.** The return is
  monthly; a rolling 30 days would straddle two months and file neither.

And one thing it refuses: bad input raises ``ValueError`` that NAMES the field, because
``fire_job`` records a failed run and advances the schedule — a typo must be legible in
the run history rather than quietly become "last month".

WHY THE BEHAVIOUR TESTS BUILD A DATABASE. Whether the fire produces a real PDF is only
observable by running the scheduler against real rows. The harness is B130/B131's,
unchanged: an in-memory SQLite database, the models created from metadata.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCHEDULER = ROOT / "backend" / "app" / "services" / "report_scheduler.py"

MONTH_START = datetime(2026, 11, 1, tzinfo=UTC)
MONTH_END = datetime(2026, 12, 1, tzinfo=UTC)


def _scenario(callback, seed=None):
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
                if seed is not None:
                    await seed(session)
                value = await callback(session)
            await engine.dispose()
            return value

        return asyncio.run(scenario())

    return run


# ------------------------------------------------------------------ the period
def test_no_bounds_files_the_last_complete_month() -> None:
    from app.services.report_scheduler import nch_return_period

    start, end = nch_return_period({}, now=datetime(2026, 12, 18, 12, 30, tzinfo=UTC))
    assert (start.year, start.month, start.day) == (2026, 11, 1)
    assert (end.year, end.month, end.day) == (2026, 12, 1)
    assert end > start


def test_the_default_crosses_a_year_boundary() -> None:
    from app.services.report_scheduler import nch_return_period

    start, end = nch_return_period({}, now=datetime(2026, 1, 15, 6, 0, tzinfo=UTC))
    assert (start.year, start.month, start.day) == (2025, 12, 1)
    assert (end.year, end.month, end.day) == (2026, 1, 1)


def test_explicit_bounds_are_read_and_the_end_is_exclusive() -> None:
    from app.services.report_scheduler import nch_return_period

    start, end = nch_return_period({"period_start": "2026-11-01", "period_end": "2026-12-01"})
    assert start == MONTH_START
    assert end == MONTH_END


def test_a_naive_bound_is_read_as_utc() -> None:
    from app.services.report_scheduler import nch_return_period

    start, _ = nch_return_period(
        {"period_start": "2026-11-01T00:00:00", "period_end": "2026-12-01T00:00:00Z"}
    )
    assert start.tzinfo is not None
    assert start == MONTH_START


def test_a_single_bound_names_the_one_that_is_missing() -> None:
    from app.services.report_scheduler import nch_return_period

    with pytest.raises(ValueError, match="period_end is missing"):
        nch_return_period({"period_start": "2026-11-01"})
    with pytest.raises(ValueError, match="period_start is missing"):
        nch_return_period({"period_end": "2026-12-01"})


def test_a_backwards_period_is_refused_and_says_why() -> None:
    from app.services.report_scheduler import nch_return_period

    with pytest.raises(ValueError, match="end is exclusive"):
        nch_return_period({"period_start": "2026-12-01", "period_end": "2026-11-01"})
    with pytest.raises(ValueError, match="end is exclusive"):
        nch_return_period({"period_start": "2026-11-01", "period_end": "2026-11-01"})


def test_a_bound_that_is_not_a_date_names_the_field() -> None:
    from app.services.report_scheduler import nch_return_period

    with pytest.raises(ValueError, match="period_start is not an ISO date"):
        nch_return_period({"period_start": "01/11/2026", "period_end": "2026-12-01"})
    with pytest.raises(ValueError, match="must be an ISO date string"):
        nch_return_period({"period_start": 20261101, "period_end": "2026-12-01"})


def test_a_blank_bound_falls_back_to_the_default_period() -> None:
    from app.services.report_scheduler import nch_return_period

    start, end = nch_return_period(
        {"period_start": "", "period_end": None}, now=datetime(2026, 12, 18, tzinfo=UTC)
    )
    assert (start.month, end.month) == (11, 12)


# ------------------------------------------------------------------ the envelope
def test_the_scheduler_builds_the_same_envelope_the_route_renders() -> None:
    from app.services.compliance_return import nch_return_envelope
    from app.services.report_scheduler import ReportSchedulerService

    async def compare(session):
        job = {
            "id": 1,
            "envelope_type": "nch_return_print",
            "request_params": {"period_start": "2026-11-01", "period_end": "2026-12-01"},
        }
        built = await ReportSchedulerService()._build_envelope(session, job)
        direct = await nch_return_envelope(session, MONTH_START, MONTH_END)
        return built, direct

    built, direct = _scenario(compare)()
    assert built["report_type"] == "nch_return_print"
    assert built["data"]["period"] == direct["data"]["period"]
    assert [d["duty"] for d in built["data"]["duties"]] == [d["duty"] for d in direct["data"]["duties"]]
    assert "qci" in built["data"]


def test_clinical_print_stays_unschedulable_by_name() -> None:
    from app.services.report_scheduler import ReportSchedulerService

    async def build(session):
        job = {"id": 1, "envelope_type": "clinical_print", "request_params": {}}
        return await ReportSchedulerService()._build_envelope(session, job)

    with pytest.raises(ValueError, match="requires patient/case context"):
        _scenario(build)()


def test_every_registered_kind_is_schedulable_or_refused_by_name() -> None:
    """The defect class B132 closes: a kind the API accepts and the scheduler cannot fire.

    ``create_job`` validates against ``ENVELOPE_KINDS``, so a kind missing from the
    builder table is accepted, stored, listed as enabled — and fails on its first fire.
    Every kind must therefore be in the builder table, or be one the scheduler refuses
    with a sentence that says why.
    """
    from app.services.report_pdf import ENVELOPE_KINDS
    from app.services.report_scheduler import ReportSchedulerService

    source = SCHEDULER.read_text(encoding="utf-8")
    builder_block = source.split("builders = {", 1)[1].split("}", 1)[0]
    refused = ("clinical_print",)
    accepted = [
        kind
        for kind in ENVELOPE_KINDS
        if kind not in refused and f'"{kind}"' not in builder_block and kind != "nch_return_print"
    ]
    assert accepted == [], f"accepted by create_job but not schedulable: {accepted}"

    async def build(session):
        return await ReportSchedulerService()._build_envelope(
            session, {"id": 1, "envelope_type": "nch_return_print", "request_params": {}}
        )

    assert _scenario(build)()["report_type"] == "nch_return_print"


# ------------------------------------------------------------------ the fire
def test_a_scheduled_nch_return_fires_and_writes_a_pdf(tmp_path, monkeypatch) -> None:
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def fire(session):
        service = ReportSchedulerService()
        job = await service.create_job(
            session,
            name="NCH return — November",
            envelope_type="nch_return_print",
            request_params={"period_start": "2026-11-01", "period_end": "2026-12-01"},
            cadence="monthly",
        )
        run = await service.fire_job(session, job["id"], now=MONTH_END)
        return job, run, await service.job_runs(session, job["id"])

    job, run, history = _scenario(fire)()
    assert job["envelope_type"] == "nch_return_print"
    assert run["status"] == "success", run
    assert "error" not in run
    artifact = tmp_path / run["artifact"]
    assert artifact.exists()
    data = artifact.read_bytes()
    assert data.startswith(b"%PDF")
    assert run["bytes"] == len(data) > 1000
    assert history[-1]["status"] == "success"

    from pypdf import PdfReader

    text = "\n".join(page.extract_text() or "" for page in PdfReader(str(artifact)).pages)
    assert "NCH monthly return" in text
    assert "2026-11-01" in text and "2026-12-01" in text


def test_a_bad_period_records_a_failed_run_instead_of_crashing_the_scheduler(
    tmp_path, monkeypatch
) -> None:
    """The loop must never die on one job's typo — and the typo must be readable."""
    from app.services import report_scheduler as scheduler_module
    from app.services.report_scheduler import ReportSchedulerService

    monkeypatch.setattr(scheduler_module, "scheduled_reports_dir", lambda: tmp_path)

    async def fire(session):
        service = ReportSchedulerService()
        job = await service.create_job(
            session,
            name="NCH return — typo",
            envelope_type="nch_return_print",
            request_params={"period_start": "November", "period_end": "2026-12-01"},
            cadence="monthly",
        )
        run = await service.fire_job(session, job["id"], now=MONTH_END)
        return run, await service.job_runs(session, job["id"])

    run, history = _scenario(fire)()
    assert run["status"] == "failed"
    assert "period_start is not an ISO date" in run["error"]
    assert "artifact" not in run
    assert history[-1]["status"] == "failed"
    assert run["fired_at"]
