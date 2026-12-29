"""Report scheduling service — Milestone 5 "report scheduling" (Batch 116).

Admins register recurring report jobs (which print envelope, with what
request parameters, on which cadence).  The scheduler loop ticks hourly and
fires any job whose next run is due.  Each fire renders the envelope through
the Batch 115 PDF engine and writes a timestamped artifact under
``data/scheduled_reports/``, then records the run so the API can expose
last-run status.

Design notes:
* Job definitions persist in the existing ``SystemSetting`` table under the
  ``report_schedule:<id>`` key (JSON payload) — no schema migration needed.
* Runs persist in ``SystemSetting`` under the ``report_runs:<id>`` key (JSON
  list, bounded to ``MAX_RUN_HISTORY``) beside the job's own row — no schema
  migration needed.  They were an in-process dict until B134, so the first
  restart erased every recorded run and the History screen read "Never run".
* A failing fire never escapes into the loop: the run is recorded as
  ``failed`` with the error text and the schedule still advances.
"""
from __future__ import annotations

import calendar
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import get_settings
from app.core.exceptions import ResourceNotFoundException
from app.models.system_setting import SystemSetting
from app.services.compliance_return import nch_return_envelope
from app.services.report_pdf import ENVELOPE_KINDS, render_envelope_pdf
from app.services.reporting import reporting_service

logger = logging.getLogger("hhms.reports.scheduler")

SETTING_KEY_PREFIX = "report_schedule:"
RUNS_KEY_PREFIX = "report_runs:"
CADENCES = ("daily", "weekly", "monthly")
MAX_RUN_HISTORY = 50

# The NCH return is the one envelope whose builder takes a PERIOD, not a request schema.
NCH_RETURN_START_KEY = "period_start"
NCH_RETURN_END_KEY = "period_end"


def _add_one_calendar_month(moment: datetime, anchor_day: int) -> datetime:
    """One calendar month on, on ``anchor_day``, clamped to the month's own length.

    ``timedelta(days=30)`` is not a month. A job created on the 1st advanced
    1 Jan -> 31 Jan -> 2 Mar, so a monthly NCH return was filed for a period nobody
    asked for; the drift is worse the longer the job runs. ``anchor_day`` is the
    day-of-month the job was created on, kept on the job so a schedule that starts on
    the 31st files on 28/29 February and comes back to the 31st in March instead of
    losing a day every short month. The time of day is the job's own and does not move.
    """
    year, month = moment.year, moment.month + 1
    if month > 12:
        year, month = year + 1, 1
    day = min(anchor_day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def _last_complete_month(now: datetime) -> tuple[datetime, datetime]:
    """The previous calendar month as ``[start, end)``, both at midnight UTC."""
    end = now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    start = (end - timedelta(days=1)).replace(day=1)
    return start, end


def nch_return_period(
    params: dict[str, Any], *, now: datetime | None = None
) -> tuple[datetime, datetime]:
    """The period one scheduled NCH return covers.

    ``period_start`` and ``period_end`` are ISO dates and **``end`` is exclusive** — the
    same convention ``GET /indicators`` and ``GET /indicators/nch-return/pdf`` already
    use, so a job and the screen it was copied from cannot disagree by a day.

    With neither key set the job files the **last complete calendar month**. The return is
    a monthly statutory document, so a job that fires on the 1st must cover the month that
    just ended; a rolling 30 days would straddle two months and file neither.

    Bad input raises ``ValueError`` naming the field it could not read. The scheduler
    records a failed fire and advances the schedule, so a typo has to be legible in the
    run history — falling back to "last month" would file the wrong period silently.
    """

    now = now or datetime.now(UTC)

    def parse(key: str) -> datetime | None:
        raw = params.get(key)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            return None
        if not isinstance(raw, str):
            raise ValueError(f"{key} must be an ISO date string, got {type(raw).__name__}")
        try:
            parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{key} is not an ISO date: {raw!r}") from exc
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)

    start = parse(NCH_RETURN_START_KEY)
    end = parse(NCH_RETURN_END_KEY)
    if start is None and end is None:
        return _last_complete_month(now)
    if start is None or end is None:
        missing = NCH_RETURN_END_KEY if end is None else NCH_RETURN_START_KEY
        raise ValueError(f"nch_return_print needs both period bounds; {missing} is missing")
    if end <= start:
        raise ValueError(
            f"{NCH_RETURN_END_KEY} ({end.date().isoformat()}) must be after "
            f"{NCH_RETURN_START_KEY} ({start.date().isoformat()}); the end is exclusive"
        )
    return start, end


def parse_runs(raw: Any) -> list[dict[str, Any]]:
    """A stored run list, or ``[]`` when the row cannot be read.

    A corrupt history row must not take the schedule screen down with it: the
    history is the record of a run, not the run itself.  Anything that is not a
    JSON list of objects is read as no history at all.
    """
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [run for run in data if isinstance(run, dict)]


def failure_streak(runs: list[dict[str, Any]]) -> int:
    """How many of the most recent recorded runs failed, in a row.

    ``list_jobs()`` reads every job's whole history in one query and then kept only
    the last run, so the table row could not tell a job that failed once from one
    that has failed fifty times in a row — that verdict lived only in the History
    panel, behind a click.  The history is stored oldest-first, so the streak is
    counted from the tail (the same end ``last_run`` reads), and a run whose status
    is anything other than ``success`` counts as a failure — the rule the screen's
    ``summariseRuns()`` uses.  Pure, so it is tested on its own.
    """
    streak = 0
    for run in reversed(runs):
        if run.get("status") == "success":
            break
        streak += 1
    return streak


def scheduled_reports_dir() -> Path:
    root = Path(get_settings().ROOT_DIR) / "data" / "scheduled_reports"
    root.mkdir(parents=True, exist_ok=True)
    return root


class ReportSchedulerService:
    """CRUD + execution for recurring report jobs."""

    # ------------------------------------------------------------------ runs

    async def _jobs_and_runs(
        self, db: AsyncSession
    ) -> tuple[list[SystemSetting], dict[int, list[dict[str, Any]]]]:
        """Every schedule row AND every run row in ONE query — the list needs both.

        ``list_jobs()`` used to read the job rows with one SELECT and then the run
        rows with a second, so listing schedules cost two round trips to learn what
        one table already holds.  Both keys live in ``SystemSetting``, so one SELECT
        over the two prefixes returns the lot; the prefix is what tells them apart,
        and a key under neither prefix cannot be returned by this query at all.
        """
        rows = (
            await db.execute(
                select(SystemSetting)
                .where(
                    or_(
                        SystemSetting.setting_key.like(f"{SETTING_KEY_PREFIX}%"),
                        SystemSetting.setting_key.like(f"{RUNS_KEY_PREFIX}%"),
                    )
                )
                .order_by(SystemSetting.setting_key)
            )
        ).scalars().all()
        job_rows: list[SystemSetting] = []
        runs: dict[int, list[dict[str, Any]]] = {}
        for row in rows:
            key = row.setting_key
            if key.startswith(RUNS_KEY_PREFIX):
                try:
                    job_id = int(key[len(RUNS_KEY_PREFIX):])
                except ValueError:
                    continue
                runs[job_id] = parse_runs(row.setting_value)
            elif key.startswith(SETTING_KEY_PREFIX):
                job_rows.append(row)
        return job_rows, runs

    async def _load_runs(self, db: AsyncSession, job_id: int) -> list[dict[str, Any]]:
        row = (
            await db.execute(
                select(SystemSetting).where(
                    SystemSetting.setting_key == f"{RUNS_KEY_PREFIX}{job_id}"
                )
            )
        ).scalar_one_or_none()
        return [] if row is None else parse_runs(row.setting_value)

    async def _save_runs(
        self, db: AsyncSession, job_id: int, runs: list[dict[str, Any]]
    ) -> None:
        """Write the bounded history back.  One row per job, beside the job's own row."""
        kept = runs[-MAX_RUN_HISTORY:]
        key = f"{RUNS_KEY_PREFIX}{job_id}"
        row = (
            await db.execute(select(SystemSetting).where(SystemSetting.setting_key == key))
        ).scalar_one_or_none()
        payload = json.dumps(kept, sort_keys=True)
        if row is None:
            db.add(
                SystemSetting(
                    setting_key=key,
                    setting_value=payload,
                    setting_type="json",
                    description=f"Report schedule runs: {job_id}",
                    is_editable=False,
                )
            )
        else:
            row.setting_value = payload
        await db.commit()

    # ------------------------------------------------------------------ CRUD

    async def list_jobs(self, db: AsyncSession) -> list[dict[str, Any]]:
        rows, runs = await self._jobs_and_runs(db)
        jobs = []
        for row in rows:
            try:
                job = json.loads(row.setting_value)
            except (TypeError, ValueError):
                continue
            job_runs = runs.get(job.get("id"), [])
            job["last_run"] = job_runs[-1:] or None
            job["failure_streak"] = failure_streak(job_runs)
            jobs.append(job)
        return jobs

    async def create_job(
        self,
        db: AsyncSession,
        *,
        name: str,
        envelope_type: str,
        request_params: dict[str, Any],
        cadence: str,
        enabled: bool = True,
    ) -> dict[str, Any]:
        if envelope_type not in ENVELOPE_KINDS:
            raise ValueError(f"unknown envelope_type: {envelope_type!r}")
        if cadence not in CADENCES:
            raise ValueError(f"cadence must be one of {CADENCES}")
        existing = await self.list_jobs(db)
        job_id = max((j.get("id", 0) for j in existing), default=0) + 1
        now = datetime.now(UTC)
        job = {
            "id": job_id,
            "name": name.strip(),
            "envelope_type": envelope_type,
            "request_params": request_params or {},
            "cadence": cadence,
            "enabled": enabled,
            "created_at": now.isoformat(),
            "next_run_at": now.isoformat(),
        }
        if cadence == "monthly":
            # The day-of-month this job belongs to, fixed at creation: a monthly schedule
            # that starts on the 31st must not walk to the 28th and stay there.
            job["anchor_day"] = now.day
        row = SystemSetting(
            setting_key=f"{SETTING_KEY_PREFIX}{job_id}",
            setting_value=json.dumps(job, sort_keys=True),
            setting_type="json",
            description=f"Scheduled report job: {job['name']}",
            is_editable=False,
        )
        db.add(row)
        await db.commit()
        return job

    async def _get_row(self, db: AsyncSession, job_id: int) -> SystemSetting:
        row = (
            await db.execute(
                select(SystemSetting).where(SystemSetting.setting_key == f"{SETTING_KEY_PREFIX}{job_id}")
            )
        ).scalar_one_or_none()
        if row is None:
            raise ResourceNotFoundException(f"Report schedule {job_id} not found")
        return row

    async def update_job(
        self, db: AsyncSession, job_id: int, patch: dict[str, Any]
    ) -> dict[str, Any]:
        row = await self._get_row(db, job_id)
        job = json.loads(row.setting_value)
        for field in ("name", "cadence", "enabled", "request_params", "envelope_type"):
            if field in patch and patch[field] is not None:
                job[field] = patch[field]
        if job["cadence"] not in CADENCES:
            raise ValueError(f"cadence must be one of {CADENCES}")
        if job["envelope_type"] not in ENVELOPE_KINDS:
            raise ValueError(f"unknown envelope_type: {job['envelope_type']!r}")
        row.setting_value = json.dumps(job, sort_keys=True)
        await db.commit()
        return job

    async def delete_job(self, db: AsyncSession, job_id: int) -> None:
        row = await self._get_row(db, job_id)
        await db.delete(row)
        runs_row = (
            await db.execute(
                select(SystemSetting).where(
                    SystemSetting.setting_key == f"{RUNS_KEY_PREFIX}{job_id}"
                )
            )
        ).scalar_one_or_none()
        if runs_row is not None:
            await db.delete(runs_row)
        await db.commit()

    async def job_runs(self, db: AsyncSession, job_id: int) -> list[dict[str, Any]]:
        """The persisted run history for one job — the same list after a restart."""
        return await self._load_runs(db, job_id)

    # ------------------------------------------------------------- execution

    def _advance(self, job: dict[str, Any], from_dt: datetime) -> str:
        """The job's next run. Monthly steps by the calendar, not by 30 days."""
        if job["cadence"] == "monthly":
            # ``setdefault`` keeps a job created before B133 on the day it already holds,
            # so an existing schedule is corrected rather than silently re-anchored.
            anchor_day = job.setdefault("anchor_day", from_dt.day)
            return _add_one_calendar_month(from_dt, anchor_day).isoformat()
        delta = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}[job["cadence"]]
        return (from_dt + delta).isoformat()

    async def run_due_jobs(self, db: AsyncSession, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """Fire every enabled job whose ``next_run_at`` has passed. Returns runs."""
        now = now or datetime.now(UTC)
        runs: list[dict[str, Any]] = []
        for job in await self.list_jobs(db):
            if not job.get("enabled", True):
                continue
            next_raw = job.get("next_run_at")
            if not next_raw:
                continue
            next_at = datetime.fromisoformat(next_raw)
            if next_at > now:
                continue
            run = await self.fire_job(db, job["id"], now=now)
            runs.append(run)
        return runs

    async def fire_job(self, db: AsyncSession, job_id: int, *, now: datetime | None = None) -> dict[str, Any]:
        """Render + persist one job instance; always advances the schedule."""
        now = now or datetime.now(UTC)
        row = await self._get_row(db, job_id)
        job = json.loads(row.setting_value)
        run: dict[str, Any] = {"job_id": job_id, "fired_at": now.isoformat(), "status": "success"}
        try:
            envelope = await self._build_envelope(db, job)
            pdf_bytes = render_envelope_pdf(envelope)
            safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in job["name"])
            stamp = now.strftime("%Y%m%dT%H%M%SZ")
            artifact = scheduled_reports_dir() / f"{safe_name}_{stamp}.pdf"
            artifact.write_bytes(pdf_bytes)
            run.update({"artifact": artifact.name, "bytes": len(pdf_bytes)})
        except Exception as exc:  # noqa: BLE001 — scheduler must never crash
            logger.exception("Scheduled report %s failed", job_id)
            run.update({"status": "failed", "error": str(exc)})
        finally:
            job["next_run_at"] = self._advance(job, now)
            row.setting_value = json.dumps(job, sort_keys=True)
            await db.commit()
            history = await self._load_runs(db, job_id)
            history.append(run)
            await self._save_runs(db, job_id, history)
        return run

    async def _build_envelope(self, db: AsyncSession, job: dict[str, Any]) -> dict[str, Any]:
        """Dispatch the job's envelope type to the matching reporting builder."""
        etype = job["envelope_type"]
        params = dict(job.get("request_params") or {})
        builders = {
            "invoice_print": "build_invoice_print_envelope",
            "collection_summary_print": "build_collection_summary_print_envelope",
            "receivables_aging_print": "build_receivables_aging_print_envelope",
            "invoice_receipt_continuity_print": "build_invoice_receipt_continuity_print_envelope",
            "receipt_numbering_continuity_print": "build_receipt_numbering_continuity_print_envelope",
            "invoice_payment_reconciliation_print": "build_invoice_payment_reconciliation_print_envelope",
            "payment_method_summary_print": "build_payment_method_summary_print_envelope",
            "payment_method_overpayment_print": "build_payment_method_overpayment_print_envelope",
            "invoice_overpayment_print": "build_invoice_overpayment_print_envelope",
            "invoice_settlement_audit_print": "build_invoice_settlement_audit_print_envelope",
            "refund_audit_print": "build_refund_audit_print_envelope",
            "discharge_audit_print": "build_discharge_audit_print_envelope",
            "opd_queue_summary_print": "build_opd_queue_summary_print_envelope",
            "ward_occupancy_print": "build_ward_occupancy_print_envelope",
            "investigation_billing_reconciliation_print": "build_investigation_billing_reconciliation_print_envelope",
        }
        if etype == "clinical_print":
            raise ValueError("clinical_print requires patient/case context and cannot be scheduled generically")
        if etype == "nch_return_print":
            start, end = nch_return_period(params)
            return await nch_return_envelope(db, start, end)
        method_name = builders.get(etype)
        if method_name is None:
            raise ValueError(f"scheduling not supported for envelope_type {etype!r}")
        builder = getattr(reporting_service, method_name)
        request = self._make_request(etype, params)
        envelope = await builder(db, request)
        return envelope.model_dump(mode="json")

    @staticmethod
    def _make_request(etype: str, params: dict[str, Any]):
        from app.schemas import reporting as R

        mapping = {
            "invoice_print": R.InvoicePrintRequest,
            "collection_summary_print": R.CollectionSummaryPrintRequest,
            "receivables_aging_print": R.ReceivablesAgingPrintRequest,
            "invoice_receipt_continuity_print": R.InvoiceReceiptContinuityPrintRequest,
            "receipt_numbering_continuity_print": R.ReceiptNumberingContinuityPrintRequest,
            "invoice_payment_reconciliation_print": R.InvoicePaymentReconciliationPrintRequest,
            "payment_method_summary_print": R.PaymentMethodSummaryPrintRequest,
            "payment_method_overpayment_print": R.PaymentMethodOverpaymentPrintRequest,
            "invoice_overpayment_print": R.InvoiceOverpaymentPrintRequest,
            "invoice_settlement_audit_print": R.InvoiceSettlementAuditPrintRequest,
            "refund_audit_print": R.RefundAuditPrintRequest,
            "discharge_audit_print": R.DischargeAuditPrintRequest,
            "opd_queue_summary_print": R.OPDQueueSummaryPrintRequest,
            "ward_occupancy_print": R.WardOccupancyPrintRequest,
            "investigation_billing_reconciliation_print": R.InvestigationBillingReconciliationPrintRequest,
        }
        cls = mapping.get(etype)
        if cls is None:
            raise ValueError(f"no request schema for envelope_type {etype!r}")
        return cls(**params)


report_scheduler_service = ReportSchedulerService()

__all__ = [
    "ReportSchedulerService",
    "report_scheduler_service",
    "scheduled_reports_dir",
    "nch_return_period",
    "CADENCES",
]
