"""HHMS Infection Event (surveillance register) ORM model.

The infection family of NABH PSQ.3 asks for rates that are a count of *cases* over an
exposure denominator. B119 supplied the bed-days and B120 the device-days; this is the
numerator - the register itself.

It is a register of **events**, not a census: one row per infection a clinician
diagnosed, with the site it occurred at, the device it was associated with (when the
site is device-associated), the organism grown and the day the infection was judged to
have begun.

Two things this table deliberately does not do:

* It does not derive the site from the device. A ventilator-associated pneumonia is a
  clinical diagnosis with a date; the device the patient was on is *associated* with
  it, and recording the association as a fact is different from inferring it.
* It does not carry a "resolved" flag. A rate counts onsets in a period; the day a
  patient recovered is a clinical note, not a surveillance datum.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

#: The sites this register can record, and the device each is associated with.
#:
#: ``None`` means the site is not device-associated - a surgical site infection is
#: counted against procedures, which HHMS does not record, so it is *not* here yet.
INFECTION_SITE_DEVICES: dict[str, str | None] = {
    "vap": "ventilator",
    "cauti": "urinary_catheter",
    "bsi": "central_line",
}


class InfectionEvent(Base):
    """One diagnosed healthcare-associated infection."""

    __tablename__ = "InfectionEvent"
    __table_args__ = (
        UniqueConstraint(
            "admission_id",
            "site",
            "onset_date",
            name="uq_InfectionEvent_admission_id_site_onset_date",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    admission_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("Admission.id", name="fk_infection_event_admission"),
        nullable=False,
        index=True,
    )
    #: One of ``INFECTION_SITE_DEVICES`` - ``vap``, ``cauti`` or ``bsi``.
    site: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    #: The organism grown, where a culture was sent. Unknown is NULL, not "none grown".
    organism: Mapped[str | None] = mapped_column(String(120), nullable=True)
    #: The day the infection was judged to have begun, stored at midnight in the
    #: hospital's timezone.
    onset_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    recorded_by: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("User.id", name="fk_infection_event_recorded_by"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


__all__ = ["INFECTION_SITE_DEVICES", "InfectionEvent"]
