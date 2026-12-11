"""A feedback and complaints register, so patient experience has data (B125).

`docs/NABH-PSQ3.md` lists, cheapest first, what would move each PSQ.3 family. Its
fourth item was "feedback and complaints register - one table", and patient experience
was the one family holding no data at all: nothing in HHMS recorded what a patient
thought.

This is that table. One row per thing a patient said: what kind it was, how it
reached the hospital, what it was about when it was a complaint, the rating when one
was given, when it arrived, and where the response has got to.

The constraints are the rules, not decoration:

* A complaint carries a category, and nothing else carries one.
* The rating is a point on the declared one-to-five scale, or nothing at all.
* Resolved means resolved on a date and by somebody; open means neither.
* A resolution cannot precede the feedback it answers.
* Feedback never names both an admission and a visit.
* The vocabularies are closed sets.

A patient is optional. A suggestion-box slip names nobody, and a register that refused
anonymous feedback would collect only the feedback people were willing to sign.

Revision ID: 0051_feedback_register
Revises: 0050_consent_register
"""

import sqlalchemy as sa

from alembic import op

revision = "0051_feedback_register"
down_revision = "0050_consent_register"
branch_labels = None
depends_on = None

_TYPES = "'complaint', 'compliment', 'suggestion'"
_CHANNELS = "'in_person', 'phone', 'letter', 'email', 'box', 'other'"
_CATEGORIES = (
    "'waiting_time', 'staff_behaviour', 'cleanliness', 'billing', "
    "'clinical_care', 'medicines', 'other'"
)
_STATUSES = "'open', 'resolved'"

#: The rating scale. Kept in step with app.models.feedback.RATING_MIN/RATING_MAX.
_RATING_MIN = 1
_RATING_MAX = 5


def upgrade() -> None:
    op.create_table(
        "Feedback",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("patient_id", sa.Integer(), nullable=True),
        sa.Column("admission_id", sa.Integer(), nullable=True),
        sa.Column("visit_id", sa.Integer(), nullable=True),
        sa.Column("feedback_type", sa.String(length=16), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("complaint_category", sa.String(length=32), nullable=True),
        sa.Column("rating", sa.Integer(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="open"
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.Integer(), nullable=True),
        sa.Column("resolution_notes", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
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
            f"feedback_type IN ({_TYPES})",
            name="ck_Feedback_type_known",
        ),
        sa.CheckConstraint(
            f"channel IN ({_CHANNELS})",
            name="ck_Feedback_channel_known",
        ),
        sa.CheckConstraint(
            f"status IN ({_STATUSES})",
            name="ck_Feedback_status_known",
        ),
        sa.CheckConstraint(
            f"complaint_category IS NULL OR complaint_category IN ({_CATEGORIES})",
            name="ck_Feedback_category_known",
        ),
        sa.CheckConstraint(
            "(feedback_type = 'complaint') = (complaint_category IS NOT NULL)",
            name="ck_Feedback_complaint_has_category",
        ),
        sa.CheckConstraint(
            f"rating IS NULL OR (rating BETWEEN {_RATING_MIN} AND {_RATING_MAX})",
            name="ck_Feedback_rating_on_scale",
        ),
        sa.CheckConstraint(
            "(status = 'resolved') = (resolved_at IS NOT NULL)",
            name="ck_Feedback_resolved_at_iff_resolved",
        ),
        sa.CheckConstraint(
            "(resolved_at IS NOT NULL) = (resolved_by IS NOT NULL)",
            name="ck_Feedback_resolver_iff_resolved",
        ),
        sa.CheckConstraint(
            "resolved_at IS NULL OR resolved_at >= received_at",
            name="ck_Feedback_resolution_not_before_receipt",
        ),
        sa.CheckConstraint(
            "NOT (admission_id IS NOT NULL AND visit_id IS NOT NULL)",
            name="ck_Feedback_one_episode",
        ),
        sa.ForeignKeyConstraint(
            ["patient_id"], ["Patient.id"], name="fk_feedback_patient"
        ),
        sa.ForeignKeyConstraint(
            ["admission_id"], ["Admission.id"], name="fk_feedback_admission"
        ),
        sa.ForeignKeyConstraint(["visit_id"], ["Visit.id"], name="fk_feedback_visit"),
        sa.ForeignKeyConstraint(
            ["resolved_by"], ["User.id"], name="fk_feedback_resolved_by"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_Feedback"),
    )
    op.create_index("ix_Feedback_patient_id", "Feedback", ["patient_id"], unique=False)
    op.create_index(
        "ix_Feedback_admission_id", "Feedback", ["admission_id"], unique=False
    )
    op.create_index("ix_Feedback_visit_id", "Feedback", ["visit_id"], unique=False)
    op.create_index(
        "ix_Feedback_feedback_type", "Feedback", ["feedback_type"], unique=False
    )
    op.create_index(
        "ix_Feedback_complaint_category",
        "Feedback",
        ["complaint_category"],
        unique=False,
    )
    op.create_index("ix_Feedback_status", "Feedback", ["status"], unique=False)
    op.create_index("ix_Feedback_received_at", "Feedback", ["received_at"], unique=False)
    op.create_index("ix_Feedback_resolved_at", "Feedback", ["resolved_at"], unique=False)
    op.create_index("ix_Feedback_resolved_by", "Feedback", ["resolved_by"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_Feedback_resolved_by", table_name="Feedback")
    op.drop_index("ix_Feedback_resolved_at", table_name="Feedback")
    op.drop_index("ix_Feedback_received_at", table_name="Feedback")
    op.drop_index("ix_Feedback_status", table_name="Feedback")
    op.drop_index("ix_Feedback_complaint_category", table_name="Feedback")
    op.drop_index("ix_Feedback_feedback_type", table_name="Feedback")
    op.drop_index("ix_Feedback_visit_id", table_name="Feedback")
    op.drop_index("ix_Feedback_admission_id", table_name="Feedback")
    op.drop_index("ix_Feedback_patient_id", table_name="Feedback")
    op.drop_table("Feedback")
