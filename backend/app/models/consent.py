"""HHMS Consent (records and consent) ORM model.

PSQ.3's "Records and consent" family asks for consent completeness, medical record
completeness and certificate turnaround. `docs/NABH-PSQ3.md` ranked the consent
register third, cheapest first, and named exactly what was missing: "the consent that
should precede a procedure" was not recorded anywhere, while the certificate that
follows it was.

`Consent` is a register of decisions, not a form: one row per consent somebody
recorded, saying which patient it was for, which episode it belongs to, what it
authorised, whether it was given, refused or withdrawn, and who took it.

Five things this table deliberately does not do:

* It does not store a rate. `consent_coverage_inpatient` is computed from these rows
  and the discharge register by `app.services.indicators`, so a dashboard figure
  cannot disagree with the register it came from.
* It does not require a procedure master. HHMS keeps no procedure list (that is the
  theatre-list gap, separately recorded), so a procedure consent carries the procedure
  in the consenting clinician's own words. A free-text name is a weaker denominator
  than a coded one and this file says so rather than implying a procedure register
  exists.
* It does not accept a consent belonging to no episode and no two episodes at once.
  A consent authorises something for somebody at a time; a row with no episode cannot
  be checked against a discharge, and a row with both cannot say which one it covered.
* It does not let a withdrawal exist without a date, or precede the consent it
  withdraws. "Withdrawn" with no day would let a consent count as live forever, and a
  withdrawal stamped before the consent is a clock or a typo.
* It does not infer a witness. Where the law expects one (HIV testing, research) the
  register requires a name, and where it does not, a blank witness is the honest
  record of a consent taken without one.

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

#: What a consent can authorise.
CONSENT_TYPES: tuple[str, ...] = (
    "procedure",
    "anaesthesia",
    "blood_transfusion",
    "hiv_testing",
    "photography",
    "research",
    "other",
)

#: The types where a witness is expected, and therefore required by the register.
#:
#: HIV testing and research participation are the two where Indian practice expects a
#: witness to the consent itself; a procedure consent is witnessed by routine and a
#: blank witness there is a fact the register records rather than a row it refuses.
CONSENT_WITNESS_REQUIRED: tuple[str, ...] = ("hiv_testing", "research")

#: Whether the decision was given, refused, or given and later withdrawn.
CONSENT_STATUSES: tuple[str, ...] = ("obtained", "refused", "withdrawn")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    """A CHECK expression pinning ``column`` to ``values``."""

    joined = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({joined})"


def _witness_required_rule() -> str:
    """The CHECK expression that requires a witness name for the types that need one."""

    joined = ", ".join(f"'{value}'" for value in CONSENT_WITNESS_REQUIRED)
    return (
        f"consent_type NOT IN ({joined}) OR "
        "(witness_name IS NOT NULL AND length(trim(witness_name)) > 0)"
    )


class Consent(Base):
    """One recorded consent decision, and the episode it belongs to."""

    # The CHECK constraints are named bare (``status_known``) because the metadata
    # naming convention prefixes ``ck_%(table_name)s_``; the stored names are
    # ``ck_Consent_status_known`` and so on, which is what migration 0050 creates.

    __tablename__ = "Consent"
    __table_args__ = (
        # The same decision recorded twice against the same patient, type and moment is
        # a double entry. A genuine second consent for the same type is taken at a
        # different time, and the register keeps both.
        UniqueConstraint(
            "patient_id",
            "consent_type",
            "consent_at",
            name="uq_Consent_patient_id_consent_type_consent_at",
        ),
        CheckConstraint(_in_list("consent_type", CONSENT_TYPES), name="type_known"),
        CheckConstraint(_in_list("status", CONSENT_STATUSES), name="status_known"),
        # Exactly one episode. A consent authorises something for somebody at a time:
        # with no episode it cannot be checked against a discharge, and with both it
        # cannot say which one it covered.
        CheckConstraint(
            "("
            "(admission_id IS NOT NULL AND visit_id IS NULL) OR "
            "(admission_id IS NULL AND visit_id IS NOT NULL)"
            ")",
            name="one_episode",
        ),
        # A procedure consent names the procedure. HHMS has no procedure master, so the
        # name is free text - but a procedure consent with no procedure at all is a
        # signature authorising nothing, and the register refuses it.
        CheckConstraint(
            "consent_type <> 'procedure' OR "
            "(procedure_name IS NOT NULL AND length(trim(procedure_name)) > 0)",
            name="procedure_named",
        ),
        CheckConstraint(_witness_required_rule(), name="witness_present"),
        # Withdrawn means withdrawn on a date, and a date means withdrawn. A withdrawn
        # consent with no day would count as live forever.
        CheckConstraint(
            "(status = 'withdrawn') = (withdrawn_at IS NOT NULL)",
            name="withdrawn_at_iff_withdrawn",
        ),
        # A withdrawal cannot precede the consent it withdraws.
        CheckConstraint(
            "withdrawn_at IS NULL OR withdrawn_at >= consent_at",
            name="withdrawal_not_before_consent",
        ),
        # There is no "obtained_by is not null" check here: the column is NOT NULL, and
        # a CHECK that restates it would be a constraint that can never fail. B123's
        # lesson was that a vacuous check reads as a guarantee and proves nothing.
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    #: The patient the consent is about.
    patient_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("Patient.id", name="fk_consent_patient"),
        nullable=False,
        index=True,
    )
    #: The inpatient episode, when the consent covers an admission. Exactly one of this
    #: and ``visit_id`` is set - see the module docstring.
    admission_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("Admission.id", name="fk_consent_admission"),
        nullable=True,
        index=True,
    )
    #: The outpatient visit, when the consent covers a visit rather than an admission.
    visit_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("Visit.id", name="fk_consent_visit"),
        nullable=True,
        index=True,
    )
    #: One of ``CONSENT_TYPES``.
    consent_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    #: What was authorised, in the consenting clinician's words. Required for a
    #: ``procedure`` consent and free text everywhere else, because no procedure master
    #: exists in this product.
    procedure_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: One of ``CONSENT_STATUSES``.
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, index=True, default="obtained"
    )
    #: When the decision was recorded. The period every count is taken over.
    consent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    #: Set if and only if ``status`` is ``withdrawn``, and never before ``consent_at``.
    withdrawn_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: The staff member who took the consent. Required, so no consent is unattributed.
    obtained_by: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("User.id", name="fk_consent_obtained_by"),
        nullable=False,
        index=True,
    )
    #: The witness, where one was present. Required for ``CONSENT_WITNESS_REQUIRED``.
    witness_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    #: Anything the register should carry, in the recorder's words. Not parsed.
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
    "CONSENT_STATUSES",
    "CONSENT_TYPES",
    "CONSENT_WITNESS_REQUIRED",
    "Consent",
]
