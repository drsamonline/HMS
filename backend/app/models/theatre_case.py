"""HHMS theatre list ORM model.

`docs/NABH-PSQ3.md` ends its ranked list with one item, and it is the most
expensive: a theatre list with planned and actual times. Four things wait on it —
theatre utilisation, cancelled procedures, return to theatre, and the surgical-site
infection denominator the infection family has named as missing since B121.

`TheatreCase` is that list. One row per case booked into a theatre: which patient,
which episode, which theatre, the procedure in the operating surgeon's words, the
time it was **booked** for and the time it actually **ran**.

What this table deliberately does not do:

* It does not require an admission. A day-care procedure under local anaesthetic is
  a real procedure and counts in the surgical-site-infection denominator; a theatre
  list that refused it would report an infection rate over the wrong population. The
  admission is required only for the one question that cannot be answered without
  it — return to theatre, which is a second operation on the **same** episode.
* It does not keep a theatre master. ``theatre`` is the room as it is written on the
  list, because this product has no theatre register and inventing one here would
  put a second source of truth beside the first.
* It does not keep a procedure master either. ``procedure`` is free text for the same
  reason `Consent` gives: a procedure coded from a list this product invented would
  not be the procedure the surgeon performed.
* It does not let a performed case exist without both actual times, or a scheduled
  case carry them. "Performed" with no start is a claim nobody can check, and actual
  times on a case that has not happened is a clock or a copy-paste.
* It does not let "cancelled" exist without a reason, or a reason on a case that ran.
* It does not store a utilisation figure. Booked minutes, used minutes, cancellations
  and returns are computed from these rows by `app.services.indicators`, so a
  dashboard figure cannot disagree with the list it came from.

Project : Hospital Homoeopathic Management System (HHMS)
Author  : Dr. Sohil Momin
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

#: Where a case on the list has got to.
THEATRE_STATUSES: tuple[str, ...] = ("scheduled", "performed", "cancelled")

#: Why a booked case did not run. Required for a cancellation, refused otherwise.
CANCELLATION_REASONS: tuple[str, ...] = (
    "patient",
    "surgeon",
    "theatre_unavailable",
    "infection",
    "other",
)


def _in_list(column: str, values: tuple[str, ...]) -> str:
    """A CHECK expression pinning ``column`` to ``values``."""

    joined = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({joined})"


class TheatreCase(Base):
    """One case booked into a theatre, and what actually happened to it."""

    # The CHECK constraints are named bare (``status_known``) because the metadata
    # naming convention prefixes ``ck_%(table_name)s_``; the stored names are
    # ``ck_TheatreCase_status_known`` and so on, which is what migration 0052 creates.

    __tablename__ = "TheatreCase"
    __table_args__ = (
        CheckConstraint(_in_list("status", THEATRE_STATUSES), name="status_known"),
        CheckConstraint(
            "cancellation_reason IS NULL OR "
            + _in_list("cancellation_reason", CANCELLATION_REASONS),
            name="cancellation_reason_known",
        ),
        # The booked slot is a window, and a window that ends before it starts is not
        # a booking, it is a typo.
        CheckConstraint("scheduled_end > scheduled_start", name="scheduled_window_ordered"),
        # The actual slot is a window too, whenever it exists.
        CheckConstraint(
            "actual_end IS NULL OR actual_start IS NULL OR actual_end > actual_start",
            name="actual_window_ordered",
        ),
        # Performed means it ran, on a start and an end. Both, or the case is not
        # performed - a case with an actual start and no end is still in theatre, and
        # this product has no "in progress" state to pretend otherwise with.
        CheckConstraint(
            "(status = 'performed') = "
            "(actual_start IS NOT NULL AND actual_end IS NOT NULL)",
            name="performed_has_actuals",
        ),
        # Cancelled means cancelled for a reason, and nothing else carries one.
        CheckConstraint(
            "(status = 'cancelled') = (cancellation_reason IS NOT NULL)",
            name="cancelled_has_reason",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    #: The patient. Always known: a theatre list entry that names nobody cannot be
    #: put in front of the person who has to be anaesthetised.
    patient_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("Patient.id", name="fk_theatre_case_patient"),
        nullable=False,
        index=True,
    )
    #: The inpatient episode, when the case belongs to one. Optional: day-care is a
    #: procedure without an admission, and it still counts as a procedure.
    admission_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("Admission.id", name="fk_theatre_case_admission"),
        nullable=True,
        index=True,
    )
    #: The theatre as it is written on the list. Free text: no theatre master exists.
    theatre: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: The procedure in the surgeon's words. Free text, for the reason `Consent` gives.
    procedure: Mapped[str] = mapped_column(String(200), nullable=False)
    #: When the case was booked to start, and to end. The booking is the denominator of
    #: utilisation: a slot that was booked and not used is idle theatre time, which is
    #: exactly what a utilisation figure is for.
    scheduled_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    scheduled_end: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    #: When it actually started and ended. Set if and only if the case was performed.
    actual_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    actual_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: One of ``THEATRE_STATUSES``.
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, index=True, default="scheduled"
    )
    #: One of ``CANCELLATION_REASONS``, set if and only if the case was cancelled.
    cancellation_reason: Mapped[str | None] = mapped_column(
        String(32), nullable=True, index=True
    )
    #: Anything the list has to say, in the recorder's words. Not parsed.
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


__all__ = ["CANCELLATION_REASONS", "THEATRE_STATUSES", "TheatreCase"]
