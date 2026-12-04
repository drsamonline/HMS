"""A patient-safety incident, or a near-miss that could have been one.

NABH PSQ.1 asks a hospital to record incidents and show that they were reviewed.
The pharmacovigilance register (`app.models.adverse_event`) is not that register:
it records harm from a homoeopathic *product*, which is one kind of incident and a
legal duty of its own. A fall in the ward, a wrong-patient sample, a pressure ulcer
that was not there on admission - none of those are adverse drug events, and until
this table existed the mapping in `docs/NABH-MAPPING.md` said so.

Three things make this a register rather than a list:

* it records **what happened and when**, separately from **who recorded it** and
  **when it was recorded**, because the delay is itself reportable;
* a **near-miss** is a severity, not an omission - the events worth reviewing most
  are the ones where nobody was hurt;
* an incident is **reviewed before it is closed**, and the closure keeps both the
  reviewer and the closure note. A register where "closed" means "deleted" is a
  register an assessor cannot read.

Project : Hospital Homoeopathic Management System (HHMS)
Author  : Dr. Sohil Momin
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


#: What kind of event this is. The first four are the patient-safety indicators
#: PSQ.3 names; `sentinel` and `other` are there so an event that fits none of them
#: is still recorded rather than forced into a category that would misreport it.
INCIDENT_TYPES = (
    "fall",
    "pressure_ulcer",
    "wrong_patient",
    "sentinel",
    "medication_error",
    "other",
)

#: How bad it was. `near_miss` is first on purpose: it is the grade a hospital
#: learns from, and the one an incident form is most often designed to lose.
SEVERITIES = ("near_miss", "minor", "moderate", "major", "sentinel")

#: Where an incident sits in its own life. `open` -> `under_review` -> `closed`.
STATUSES = ("open", "under_review", "closed")


class Incident(Base):
    """One incident or near-miss, and what was done about it."""

    __tablename__ = "Incident"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)

    #: Nullable: a near-miss may be found in a corridor with no patient attached,
    #: and refusing to record it because nobody was harmed would lose the event.
    patient_id: Mapped[int | None] = mapped_column(
        ForeignKey("Patient.id"), nullable=True, index=True
    )

    incident_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(20), nullable=False, index=True)

    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    #: Where it happened - ward, OPD, pharmacy. Free text, because a hospital's
    #: own names for its rooms are the ones its staff will use.
    location: Mapped[str | None] = mapped_column(String(200), nullable=True)

    description: Mapped[str] = mapped_column(Text, nullable=False)
    immediate_action: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="open", server_default="open", index=True
    )

    recorded_by: Mapped[int] = mapped_column(Integer, nullable=False)

    reviewed_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    closed_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    closure_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


__all__ = ["INCIDENT_TYPES", "SEVERITIES", "STATUSES", "Incident"]
