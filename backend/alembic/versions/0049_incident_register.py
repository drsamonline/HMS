"""A safety incident register, so three PSQ.3 families have a record (B123).

`docs/NABH-PSQ3.md` lists, cheapest first, what would move each PSQ.3 family. Its
second item was "one table with patient or staff, category, severity, review and
closure", and it is the one table that unlocks three families at once: patient safety
(falls, pressure ulcers, sentinel events, wrong-patient events), the rest of medication
safety (medication errors, look-alike/sound-alike incidents) and staff safety
(needle-stick injuries and staff injury reporting).

This is that table. One row per recorded incident, with the day it happened, the day it
was reported, who it happened to, the category, the severity and where the review has
got to.

The constraints are the rules, not decoration:

* A category pinned to a person kind cannot be recorded against another - a
  needle-stick is a staff injury, a fall is a patient incident.
* A staff incident carries no admission, so a staff injury is never divided by patient
  bed-days.
* A report cannot precede the incident it reports.
* A closed review has a closing date, and a closing date means the review is closed.

Revision ID: 0049_incident_register
Revises: 0048_hand_hygiene_audit
"""

import sqlalchemy as sa

from alembic import op

revision = "0049_incident_register"
down_revision = "0048_hand_hygiene_audit"
branch_labels = None
depends_on = None

_PERSON_KINDS = "'patient', 'staff', 'visitor'"
_CATEGORIES = (
    "'fall', 'pressure_ulcer', 'medication_error', 'wrong_patient', "
    "'look_alike_sound_alike', 'needle_stick', 'other'"
)
_SEVERITIES = "'near_miss', 'minor', 'moderate', 'severe', 'sentinel'"
_REVIEW_STATUSES = "'open', 'under_review', 'closed'"

#: The categories that are not opinions: a fall is a patient incident, a needle-stick
#: is a staff injury. Kept in step with app.models.incident.INCIDENT_CATEGORIES.
_PINNED = (
    ("fall", "patient"),
    ("pressure_ulcer", "patient"),
    ("medication_error", "patient"),
    ("wrong_patient", "patient"),
    ("look_alike_sound_alike", "patient"),
    ("needle_stick", "staff"),
)


def upgrade() -> None:
    op.create_table(
        "Incident",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("person_kind", sa.String(length=16), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column(
            "review_status",
            sa.String(length=16),
            nullable=False,
            server_default="open",
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("admission_id", sa.Integer(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("recorded_by", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            f"person_kind IN ({_PERSON_KINDS})", name="ck_Incident_person_kind_known"
        ),
        sa.CheckConstraint(
            f"category IN ({_CATEGORIES})", name="ck_Incident_category_known"
        ),
        sa.CheckConstraint(
            f"severity IN ({_SEVERITIES})", name="ck_Incident_severity_known"
        ),
        sa.CheckConstraint(
            f"review_status IN ({_REVIEW_STATUSES})",
            name="ck_Incident_review_status_known",
        ),
        sa.CheckConstraint(
            "("
            + " AND ".join(
                f"(category <> '{category}' OR person_kind = '{person}')"
                for category, person in _PINNED
            )
            + ")",
            name="ck_Incident_category_matches_person_kind",
        ),
        sa.CheckConstraint(
            "reported_at >= occurred_at",
            name="ck_Incident_reported_not_before_occurred",
        ),
        sa.CheckConstraint(
            "(review_status = 'closed') = (closed_at IS NOT NULL)",
            name="ck_Incident_closed_at_iff_closed",
        ),
        sa.CheckConstraint(
            "person_kind <> 'staff' OR admission_id IS NULL",
            name="ck_Incident_staff_incident_has_no_admission",
        ),
        sa.ForeignKeyConstraint(
            ["admission_id"], ["Admission.id"], name="fk_incident_admission"
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by"], ["User.id"], name="fk_incident_recorded_by"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_Incident"),
        sa.UniqueConstraint(
            "admission_id",
            "category",
            "occurred_at",
            name="uq_Incident_admission_id_category_occurred_at",
        ),
    )
    op.create_index("ix_Incident_occurred_at", "Incident", ["occurred_at"], unique=False)
    op.create_index("ix_Incident_reported_at", "Incident", ["reported_at"], unique=False)
    op.create_index("ix_Incident_person_kind", "Incident", ["person_kind"], unique=False)
    op.create_index("ix_Incident_category", "Incident", ["category"], unique=False)
    op.create_index("ix_Incident_severity", "Incident", ["severity"], unique=False)
    op.create_index(
        "ix_Incident_review_status", "Incident", ["review_status"], unique=False
    )
    op.create_index("ix_Incident_admission_id", "Incident", ["admission_id"], unique=False)
    op.create_index("ix_Incident_recorded_by", "Incident", ["recorded_by"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_Incident_recorded_by", table_name="Incident")
    op.drop_index("ix_Incident_admission_id", table_name="Incident")
    op.drop_index("ix_Incident_review_status", table_name="Incident")
    op.drop_index("ix_Incident_severity", table_name="Incident")
    op.drop_index("ix_Incident_category", table_name="Incident")
    op.drop_index("ix_Incident_person_kind", table_name="Incident")
    op.drop_index("ix_Incident_reported_at", table_name="Incident")
    op.drop_index("ix_Incident_occurred_at", table_name="Incident")
    op.drop_table("Incident")
