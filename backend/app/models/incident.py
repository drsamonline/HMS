"""HHMS Incident (safety register) ORM model.

PSQ.3 asks a hospital to report its safety incidents: patient falls, pressure ulcers,
wrong-patient events, medication errors, look-alike/sound-alike confusions, sentinel
events and staff injuries. `docs/NABH-PSQ3.md` ranks this table as the cheapest next
thing that moves a family - one table unlocks three of them, because all three ask the
same question about the same kind of record.

It is a register of **incidents**, not a form builder: one row per incident somebody
recorded, saying who it happened to, what it was, how bad it was, when it was reported
and where the review has got to.

Four things this table deliberately does not do:

* It does not store a rate, a count or a percentage. Every PSQ.3 number is computed
  from these rows by `app.services.indicators`, so a figure on a dashboard cannot
  disagree with the register it came from.
* It does not derive the category from the severity, or the person from the category's
  usual victim. A fall is a patient incident *by definition* (see
  ``INCIDENT_CATEGORIES``) and the database refuses the row if it is not, but "how bad"
  is a judgement a clinician records, not a value inferred from the category.
* It does not carry a "resolved" note. Whether the review is finished is a status, and
  the day it closed is a date; both are recorded, and the register refuses a closed
  review with no closing date or a closing date on an open one.
* It does not dedupe staff incidents. The uniqueness rule binds a patient incident to
  its admission, its category and its time; a staff incident has no admission, and SQL
  treats two NULLs as distinct, so the register can hold a duplicate staff report. It
  says so here rather than pretending the constraint covers it.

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
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

#: Who an incident can happen to.
INCIDENT_PERSON_KINDS: tuple[str, ...] = ("patient", "staff", "visitor")

#: The categories the register can record, and the person each one happens to.
#:
#: ``None`` means the category can happen to anybody - "other" is the honest
#: catch-all, and a register that refused it would push the incident out of the
#: register altogether. The pinned ones are pinned because they are not opinions: a
#: needle-stick is a staff injury and a fall is a patient incident, and a row that
#: says otherwise is a data-entry error the database refuses rather than a fact it
#: stores.
INCIDENT_CATEGORIES: dict[str, str | None] = {
    "fall": "patient",
    "pressure_ulcer": "patient",
    "medication_error": "patient",
    "wrong_patient": "patient",
    "look_alike_sound_alike": "patient",
    "needle_stick": "staff",
    "other": None,
}

#: How bad it was. ``near_miss`` is a real entry: nothing happened, and the register
#: exists to count the ones that nearly did.
INCIDENT_SEVERITIES: tuple[str, ...] = (
    "near_miss",
    "minor",
    "moderate",
    "severe",
    "sentinel",
)

#: Where the review has got to.
INCIDENT_REVIEW_STATUSES: tuple[str, ...] = ("open", "under_review", "closed")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    """A CHECK expression pinning ``column`` to ``values``."""

    joined = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({joined})"


def _pinned_person_kind_rules() -> str:
    """The CHECK expression that keeps a pinned category with its person kind."""

    clauses = [
        f"(category <> '{category}' OR person_kind = '{person}')"
        for category, person in INCIDENT_CATEGORIES.items()
        if person is not None
    ]
    # Every pinned pair must hold, so the clauses are ANDed. ORing them would make
    # the constraint vacuous: the clause for a different category is always true.
    return "(" + " AND ".join(clauses) + ")"


class Incident(Base):
    """One recorded safety incident, and where its review has got to."""

    # The CHECK constraints are named bare (``severity_known``) because the metadata
    # naming convention prefixes ``ck_%(table_name)s_``; the stored names are
    # ``ck_Incident_severity_known`` and so on, which is what migration 0049 creates.

    __tablename__ = "Incident"
    __table_args__ = (
        # The same incident cannot be recorded twice against the same admission. A
        # staff incident has no admission, and NULL is distinct from NULL, so this
        # binds patient incidents only - see the module docstring.
        UniqueConstraint(
            "admission_id",
            "category",
            "occurred_at",
            name="uq_Incident_admission_id_category_occurred_at",
        ),
        CheckConstraint(
            _in_list("person_kind", INCIDENT_PERSON_KINDS),
            name="person_kind_known",
        ),
        CheckConstraint(
            _in_list("category", tuple(INCIDENT_CATEGORIES)),
            name="category_known",
        ),
        CheckConstraint(
            _in_list("severity", INCIDENT_SEVERITIES),
            name="severity_known",
        ),
        CheckConstraint(
            _in_list("review_status", INCIDENT_REVIEW_STATUSES),
            name="review_status_known",
        ),
        CheckConstraint(
            _pinned_person_kind_rules(),
            name="category_matches_person_kind",
        ),
        # A report cannot precede the incident it reports. Same-day is normal and
        # allowed; a report stamped before the event is a clock or a typo, and either
        # way it is not a duration anybody can report.
        CheckConstraint(
            "reported_at >= occurred_at",
            name="reported_not_before_occurred",
        ),
        # Closed means closed on a date, and a date means closed. An open review with
        # a closing date would let "days to closure" be computed for a review that has
        # not finished, and a closed one without a date cannot be computed at all.
        CheckConstraint(
            "(review_status = 'closed') = (closed_at IS NOT NULL)",
            name="closed_at_iff_closed",
        ),
        # A staff incident is not an admission. Recording one against an inpatient
        # episode would divide a staff injury by patient bed-days.
        CheckConstraint(
            "person_kind <> 'staff' OR admission_id IS NULL",
            name="staff_incident_has_no_admission",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    #: When the incident happened. The period every rate is counted over.
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    #: When it was reported. Never earlier than the incident itself.
    reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    #: One of ``INCIDENT_PERSON_KINDS``.
    person_kind: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    #: One of ``INCIDENT_CATEGORIES``.
    category: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    #: One of ``INCIDENT_SEVERITIES``.
    severity: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    #: One of ``INCIDENT_REVIEW_STATUSES``.
    review_status: Mapped[str] = mapped_column(
        String(16), nullable=False, index=True, default="open"
    )
    #: Set if and only if ``review_status`` is ``closed``.
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: The inpatient episode, when the incident happened to an inpatient. Nullable:
    #: an outpatient fall is a patient incident with no admission to point at, and a
    #: staff incident never has one.
    admission_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("Admission.id", name="fk_incident_admission"),
        nullable=True,
        index=True,
    )
    #: What happened, in the reporter's words. Free text, and deliberately not parsed.
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Who entered the record. Required, because an unattributed incident report is an
    #: assertion nobody can follow up.
    recorded_by: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("User.id", name="fk_incident_recorded_by"),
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


__all__ = [
    "INCIDENT_CATEGORIES",
    "INCIDENT_PERSON_KINDS",
    "INCIDENT_REVIEW_STATUSES",
    "INCIDENT_SEVERITIES",
    "Incident",
]
