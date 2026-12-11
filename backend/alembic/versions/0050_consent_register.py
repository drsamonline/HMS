"""A consent register, so "records and consent" has the consent half (B124).

`docs/NABH-PSQ3.md` lists, cheapest first, what would move each PSQ.3 family. Its third
item was "one table linked to procedure", and it is what the "Records and consent"
family was short of: certificate issuance was already recorded, but not the consent
that should precede a procedure.

This is that table. One row per consent decision: which patient, which episode, what it
authorised, whether it was obtained, refused or withdrawn, when, who took it and who
witnessed it.

The constraints are the rules, not decoration:

* Exactly one episode - an admission or a visit, never neither and never both.
* A procedure consent names the procedure, because HHMS keeps no procedure master.
* HIV testing and research consents carry a witness name.
* Withdrawn means withdrawn on a date, and a withdrawal cannot precede its consent.
* The vocabularies are closed sets.

Revision ID: 0050_consent_register
Revises: 0049_incident_register
"""

import sqlalchemy as sa

from alembic import op

revision = "0050_consent_register"
down_revision = "0049_incident_register"
branch_labels = None
depends_on = None

_TYPES = (
    "'procedure', 'anaesthesia', 'blood_transfusion', 'hiv_testing', "
    "'photography', 'research', 'other'"
)
_STATUSES = "'obtained', 'refused', 'withdrawn'"

#: The types that must carry a witness. Kept in step with
#: app.models.consent.CONSENT_WITNESS_REQUIRED.
_WITNESS_REQUIRED = ("hiv_testing", "research")


def upgrade() -> None:
    op.create_table(
        "Consent",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("patient_id", sa.Integer(), nullable=False),
        sa.Column("admission_id", sa.Integer(), nullable=True),
        sa.Column("visit_id", sa.Integer(), nullable=True),
        sa.Column("consent_type", sa.String(length=32), nullable=False),
        sa.Column("procedure_name", sa.Text(), nullable=True),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="obtained"
        ),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("obtained_by", sa.Integer(), nullable=False),
        sa.Column("witness_name", sa.String(length=120), nullable=True),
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
            f"consent_type IN ({_TYPES})",
            name="ck_Consent_type_known",
        ),
        sa.CheckConstraint(
            f"status IN ({_STATUSES})",
            name="ck_Consent_status_known",
        ),
        sa.CheckConstraint(
            "("
            "(admission_id IS NOT NULL AND visit_id IS NULL) OR "
            "(admission_id IS NULL AND visit_id IS NOT NULL)"
            ")",
            name="ck_Consent_one_episode",
        ),
        sa.CheckConstraint(
            "consent_type <> 'procedure' OR "
            "(procedure_name IS NOT NULL AND length(trim(procedure_name)) > 0)",
            name="ck_Consent_procedure_named",
        ),
        sa.CheckConstraint(
            "consent_type NOT IN ("
            + ", ".join(f"'{value}'" for value in _WITNESS_REQUIRED)
            + ") OR (witness_name IS NOT NULL AND length(trim(witness_name)) > 0)",
            name="ck_Consent_witness_present",
        ),
        sa.CheckConstraint(
            "(status = 'withdrawn') = (withdrawn_at IS NOT NULL)",
            name="ck_Consent_withdrawn_at_iff_withdrawn",
        ),
        sa.CheckConstraint(
            "withdrawn_at IS NULL OR withdrawn_at >= consent_at",
            name="ck_Consent_withdrawal_not_before_consent",
        ),
        sa.ForeignKeyConstraint(
            ["patient_id"], ["Patient.id"], name="fk_consent_patient"
        ),
        sa.ForeignKeyConstraint(
            ["admission_id"], ["Admission.id"], name="fk_consent_admission"
        ),
        sa.ForeignKeyConstraint(["visit_id"], ["Visit.id"], name="fk_consent_visit"),
        sa.ForeignKeyConstraint(
            ["obtained_by"], ["User.id"], name="fk_consent_obtained_by"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_Consent"),
        sa.UniqueConstraint(
            "patient_id",
            "consent_type",
            "consent_at",
            name="uq_Consent_patient_id_consent_type_consent_at",
        ),
    )
    op.create_index("ix_Consent_patient_id", "Consent", ["patient_id"], unique=False)
    op.create_index(
        "ix_Consent_admission_id", "Consent", ["admission_id"], unique=False
    )
    op.create_index("ix_Consent_visit_id", "Consent", ["visit_id"], unique=False)
    op.create_index(
        "ix_Consent_consent_type", "Consent", ["consent_type"], unique=False
    )
    op.create_index("ix_Consent_status", "Consent", ["status"], unique=False)
    op.create_index("ix_Consent_consent_at", "Consent", ["consent_at"], unique=False)
    op.create_index("ix_Consent_obtained_by", "Consent", ["obtained_by"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_Consent_obtained_by", table_name="Consent")
    op.drop_index("ix_Consent_consent_at", table_name="Consent")
    op.drop_index("ix_Consent_status", table_name="Consent")
    op.drop_index("ix_Consent_consent_type", table_name="Consent")
    op.drop_index("ix_Consent_visit_id", table_name="Consent")
    op.drop_index("ix_Consent_admission_id", table_name="Consent")
    op.drop_index("ix_Consent_patient_id", table_name="Consent")
    op.drop_table("Consent")
