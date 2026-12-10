"""HHMS hand hygiene observation ORM model.

PSQ.3's infection family asks for a hand hygiene compliance rate, and every earlier
batch of this family has said in words that nothing here records an *audit*: the
opportunities a clinician had to clean their hands, and how many of those they took.
This table is that audit.

It is an **observation session**, not a per-moment log. A ward sister stands in a bay
for twenty minutes, counts opportunities and compliant moments, and records one row.
That is how the audit is actually done on paper, and a per-moment table would invite
an app to invent moments nobody watched.

Three things this table deliberately does not do:

* It does not store a percentage. The percentage is computed from the two counts, so
  it cannot disagree with them and cannot be typed in by hand.
* It does not record the staff member observed. Hand hygiene audits are reported by
  ward and shift; naming individuals turns a quality measure into a disciplinary
  record, and the compliance rate does not need it.
* It does not default the counts to zero. A session with no opportunities is a real
  and reportable fact ("nobody was in the bay"), and it must be recorded as such
  rather than left out.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

#: The shifts an audit session can cover. One ward, one day, one shift is one row.
HAND_HYGIENE_SHIFTS: tuple[str, ...] = ("morning", "evening", "night")


class HandHygieneObservation(Base):
    """One hand hygiene audit session: opportunities seen, and how many were taken."""

    __tablename__ = "HandHygieneObservation"
    __table_args__ = (
        UniqueConstraint(
            "ward",
            "observed_on",
            "shift",
            name="uq_HandHygieneObservation_ward_observed_on_shift",
        ),
        CheckConstraint(
            "opportunities >= 0",
            name="ck_HandHygieneObservation_opportunities_non_negative",
        ),
        CheckConstraint(
            "compliant >= 0", name="ck_HandHygieneObservation_compliant_non_negative"
        ),
        # A compliance count larger than the opportunities it came from is not a
        # compliance rate above 100% - it is two numbers that describe different
        # sessions, and a rate built from them would be a number nobody can check.
        CheckConstraint(
            "compliant <= opportunities",
            name="ck_HandHygieneObservation_compliant_within_opportunities",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    #: The ward or bay the session covered, as the hospital names it.
    ward: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    #: One of ``HAND_HYGIENE_SHIFTS``.
    shift: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    #: The day the session was held, stored at midnight in the hospital's timezone.
    observed_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    #: Moments at which hand hygiene was indicated and the observer was watching.
    opportunities: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Of those, the moments at which it was actually performed.
    compliant: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Who held the audit. Required, because an unattributed audit is an assertion.
    observer_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("User.id", name="fk_hand_hygiene_observation_observer"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


__all__ = ["HAND_HYGIENE_SHIFTS", "HandHygieneObservation"]
