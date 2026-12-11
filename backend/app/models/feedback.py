"""HHMS Feedback (patient experience) ORM model.

PSQ.3's "Patient experience" family asks for two things: patient satisfaction, and
complaints received and resolved. `docs/NABH-PSQ3.md` ranked the register that holds
them fourth, cheapest first, and said why the family was the one family with no data
at all: nothing in this product recorded what a patient thought.

`Feedback` is that register. One row per thing a patient - or the person with them -
said: whether it was a complaint, a compliment or a suggestion, how it reached the
hospital, what it was about when it was a complaint, the rating when one was given,
and where the response has got to.

What this table deliberately does not do:

* It does not require a patient. A suggestion-box slip names nobody, and a register
  that refused anonymous feedback would only collect the feedback people were willing
  to sign. ``patient_id`` is therefore optional, and the episode columns are optional
  too.
* It does not require a rating. Most complaints arrive without one, and a mean over
  the rows that carried a rating is the honest figure - with the count of those rows
  beside it, so a single five-star row cannot read as a satisfied ward.
* It does not accept a complaint with no category, or a category on something that is
  not a complaint. A complaint nobody classified cannot be routed to the department
  that has to answer it, and a compliment with a complaint category is a
  misclassification, not a compliment.
* It does not let "resolved" exist without a date and a resolver, or a resolution
  precede the complaint it answers. "Resolved" with no day is a claim nobody can
  check, and a resolution stamped before receipt is a clock or a typo.
* It does not store a rate. Satisfaction and the complaint counts are computed from
  these rows by `app.services.indicators`, so a dashboard figure cannot disagree with
  the register it came from.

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

#: What the patient said.
FEEDBACK_TYPES: tuple[str, ...] = ("complaint", "compliment", "suggestion")

#: How it reached the hospital.
FEEDBACK_CHANNELS: tuple[str, ...] = (
    "in_person",
    "phone",
    "letter",
    "email",
    "box",
    "other",
)

#: What a complaint is about. Required for a complaint, refused for anything else.
COMPLAINT_CATEGORIES: tuple[str, ...] = (
    "waiting_time",
    "staff_behaviour",
    "cleanliness",
    "billing",
    "clinical_care",
    "medicines",
    "other",
)

#: Where the response has got to.
FEEDBACK_STATUSES: tuple[str, ...] = ("open", "resolved")

#: The rating scale. One to five, and nothing else.
RATING_MIN = 1
RATING_MAX = 5


def _in_list(column: str, values: tuple[str, ...]) -> str:
    """A CHECK expression pinning ``column`` to ``values``."""

    joined = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({joined})"


class Feedback(Base):
    """One thing a patient said, and where the response has got to."""

    # The CHECK constraints are named bare (``type_known``) because the metadata
    # naming convention prefixes ``ck_%(table_name)s_``; the stored names are
    # ``ck_Feedback_type_known`` and so on, which is what migration 0051 creates.

    __tablename__ = "Feedback"
    __table_args__ = (
        CheckConstraint(_in_list("feedback_type", FEEDBACK_TYPES), name="type_known"),
        CheckConstraint(
            _in_list("channel", FEEDBACK_CHANNELS), name="channel_known"
        ),
        CheckConstraint(_in_list("status", FEEDBACK_STATUSES), name="status_known"),
        CheckConstraint(
            "complaint_category IS NULL OR "
            + _in_list("complaint_category", COMPLAINT_CATEGORIES),
            name="category_known",
        ),
        # A complaint is categorised, and nothing else is. A complaint nobody
        # classified cannot be routed; a compliment carrying a complaint category is
        # a misclassification.
        CheckConstraint(
            "(feedback_type = 'complaint') = (complaint_category IS NOT NULL)",
            name="complaint_has_category",
        ),
        # The rating is a point on the declared scale, or nothing at all. Zero is not
        # "very bad", it is an unreadable row.
        CheckConstraint(
            f"rating IS NULL OR (rating BETWEEN {RATING_MIN} AND {RATING_MAX})",
            name="rating_on_scale",
        ),
        # Resolved means resolved on a date, and a date means resolved.
        CheckConstraint(
            "(status = 'resolved') = (resolved_at IS NOT NULL)",
            name="resolved_at_iff_resolved",
        ),
        # A resolution is attributed to somebody, and attributed exactly when it
        # happened - there is no "resolved by nobody" and no resolver on an open row.
        CheckConstraint(
            "(resolved_at IS NOT NULL) = (resolved_by IS NOT NULL)",
            name="resolver_iff_resolved",
        ),
        # A resolution cannot precede the feedback it answers.
        CheckConstraint(
            "resolved_at IS NULL OR resolved_at >= received_at",
            name="resolution_not_before_receipt",
        ),
        # Feedback can name neither episode, an admission, or a visit - never both.
        # A row naming both cannot say which one it was about.
        CheckConstraint(
            "NOT (admission_id IS NOT NULL AND visit_id IS NOT NULL)",
            name="one_episode",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    #: The patient, when the feedback was signed. Optional on purpose: anonymous
    #: feedback is still feedback.
    patient_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("Patient.id", name="fk_feedback_patient"),
        nullable=True,
        index=True,
    )
    #: The inpatient episode, when the feedback was about one.
    admission_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("Admission.id", name="fk_feedback_admission"),
        nullable=True,
        index=True,
    )
    #: The outpatient visit, when the feedback was about one.
    visit_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("Visit.id", name="fk_feedback_visit"),
        nullable=True,
        index=True,
    )
    #: One of ``FEEDBACK_TYPES``.
    feedback_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    #: One of ``FEEDBACK_CHANNELS``.
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    #: One of ``COMPLAINT_CATEGORIES``, set if and only if this is a complaint.
    complaint_category: Mapped[str | None] = mapped_column(
        String(32), nullable=True, index=True
    )
    #: One to five when the patient gave a rating, otherwise nothing. Most complaints
    #: arrive without one, and the satisfaction figure reports how many it averaged.
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: When the feedback was received. The period every count is taken over.
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    #: One of ``FEEDBACK_STATUSES``.
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, index=True, default="open"
    )
    #: Set if and only if ``status`` is ``resolved``, and never before ``received_at``.
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    #: Who answered it. Set exactly when ``resolved_at`` is.
    resolved_by: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("User.id", name="fk_feedback_resolved_by"),
        nullable=True,
        index=True,
    )
    #: What was done about it, in the resolver's words. Not parsed.
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The feedback itself, in the recorder's words. Not parsed, not classified.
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


__all__ = [
    "COMPLAINT_CATEGORIES",
    "FEEDBACK_CHANNELS",
    "FEEDBACK_STATUSES",
    "FEEDBACK_TYPES",
    "RATING_MAX",
    "RATING_MIN",
    "Feedback",
]
