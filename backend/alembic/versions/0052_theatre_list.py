"""A theatre list, so utilisation, cancellations and return to theatre have data (B126).

`docs/NABH-PSQ3.md` ends its ranked list with the most expensive item: "a theatre list
with planned and actual times". Four things waited on it - theatre utilisation,
cancelled procedures, return to theatre, and the surgical-site-infection denominator
the infection family has named as missing since B121.

This is that table. One row per case booked into a theatre: the patient, the episode
when there is one, the theatre as the list writes it, the procedure in the surgeon's
words, the slot it was booked into and the times it actually ran.

The constraints are the rules, not decoration:

* Performed means it ran: both actual times, or neither.
* A cancellation carries a reason, and nothing else carries one.
* The booked slot is a window that ends after it starts, and so is the actual slot.
* The vocabularies are closed sets.

An admission is optional. A day-care procedure is a real procedure and belongs in the
surgical-site-infection denominator; the admission is required only for return to
theatre, which is a second operation on the **same** episode.

Revision ID: 0052_theatre_list
Revises: 0051_feedback_register
"""

import sqlalchemy as sa
from alembic import op

revision = "0052_theatre_list"
down_revision = "0051_feedback_register"
branch_labels = None
depends_on = None

_STATUSES = "'scheduled', 'performed', 'cancelled'"
_REASONS = "'patient', 'surgeon', 'theatre_unavailable', 'infection', 'other'"


def upgrade() -> None:
    op.create_table(
        "TheatreCase",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("patient_id", sa.Integer(), nullable=False),
        sa.Column("admission_id", sa.Integer(), nullable=True),
        sa.Column("theatre", sa.String(length=64), nullable=False),
        sa.Column("procedure", sa.String(length=200), nullable=False),
        sa.Column("scheduled_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scheduled_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actual_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actual_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="scheduled"
        ),
        sa.Column("cancellation_reason", sa.String(length=32), nullable=True),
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
            f"status IN ({_STATUSES})",
            name="ck_TheatreCase_status_known",
        ),
        sa.CheckConstraint(
            f"cancellation_reason IS NULL OR cancellation_reason IN ({_REASONS})",
            name="ck_TheatreCase_cancellation_reason_known",
        ),
        sa.CheckConstraint(
            "scheduled_end > scheduled_start",
            name="ck_TheatreCase_scheduled_window_ordered",
        ),
        sa.CheckConstraint(
            "actual_end IS NULL OR actual_start IS NULL OR actual_end > actual_start",
            name="ck_TheatreCase_actual_window_ordered",
        ),
        sa.CheckConstraint(
            "(status = 'performed') = "
            "(actual_start IS NOT NULL AND actual_end IS NOT NULL)",
            name="ck_TheatreCase_performed_has_actuals",
        ),
        sa.CheckConstraint(
            "(status = 'cancelled') = (cancellation_reason IS NOT NULL)",
            name="ck_TheatreCase_cancelled_has_reason",
        ),
        sa.ForeignKeyConstraint(
            ["patient_id"], ["Patient.id"], name="fk_theatre_case_patient"
        ),
        sa.ForeignKeyConstraint(
            ["admission_id"], ["Admission.id"], name="fk_theatre_case_admission"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_TheatreCase"),
    )
    op.create_index("ix_TheatreCase_patient_id", "TheatreCase", ["patient_id"], unique=False)
    op.create_index(
        "ix_TheatreCase_admission_id", "TheatreCase", ["admission_id"], unique=False
    )
    op.create_index("ix_TheatreCase_theatre", "TheatreCase", ["theatre"], unique=False)
    op.create_index(
        "ix_TheatreCase_scheduled_start", "TheatreCase", ["scheduled_start"], unique=False
    )
    op.create_index(
        "ix_TheatreCase_actual_start", "TheatreCase", ["actual_start"], unique=False
    )
    op.create_index("ix_TheatreCase_status", "TheatreCase", ["status"], unique=False)
    op.create_index(
        "ix_TheatreCase_cancellation_reason",
        "TheatreCase",
        ["cancellation_reason"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_TheatreCase_cancellation_reason", table_name="TheatreCase")
    op.drop_index("ix_TheatreCase_status", table_name="TheatreCase")
    op.drop_index("ix_TheatreCase_actual_start", table_name="TheatreCase")
    op.drop_index("ix_TheatreCase_scheduled_start", table_name="TheatreCase")
    op.drop_index("ix_TheatreCase_theatre", table_name="TheatreCase")
    op.drop_index("ix_TheatreCase_admission_id", table_name="TheatreCase")
    op.drop_index("ix_TheatreCase_patient_id", table_name="TheatreCase")
    op.drop_table("TheatreCase")
