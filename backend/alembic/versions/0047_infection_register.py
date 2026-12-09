"""An infection surveillance register, so the numerators exist (B121).

B119 counted bed-days and B120 counted device-days: the denominators of every PSQ.3
infection rate were in place and the family still said "there is nothing to put in the
numerator". This is the numerator - one row per diagnosed infection, with its site,
its organism and its onset date.

The site is a short code rather than a free string so a rate can select its cases
without matching prose, and the unique key is (admission, site, onset day): the same
patient can have a VAP and a CAUTI in the same month, but one site cannot begin twice
on one day and be counted twice.

Revision ID: 0047_infection_register
Revises: 0046_device_day_census
"""

from alembic import op
import sqlalchemy as sa

revision = "0047_infection_register"
down_revision = "0046_device_day_census"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "InfectionEvent",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("admission_id", sa.Integer(), nullable=False),
        sa.Column("site", sa.String(length=16), nullable=False),
        sa.Column("organism", sa.String(length=120), nullable=True),
        sa.Column("onset_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_by", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["admission_id"], ["Admission.id"], name="fk_infection_event_admission"
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by"], ["User.id"], name="fk_infection_event_recorded_by"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_InfectionEvent"),
        sa.UniqueConstraint(
            "admission_id", "site", "onset_date",
            name="uq_InfectionEvent_admission_id_site_onset_date",
        ),
    )
    op.create_index(
        "ix_InfectionEvent_admission_id", "InfectionEvent", ["admission_id"], unique=False
    )
    op.create_index("ix_InfectionEvent_site", "InfectionEvent", ["site"], unique=False)
    op.create_index(
        "ix_InfectionEvent_onset_date", "InfectionEvent", ["onset_date"], unique=False
    )
    op.create_index(
        "ix_InfectionEvent_recorded_by", "InfectionEvent", ["recorded_by"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_InfectionEvent_recorded_by", table_name="InfectionEvent")
    op.drop_index("ix_InfectionEvent_onset_date", table_name="InfectionEvent")
    op.drop_index("ix_InfectionEvent_site", table_name="InfectionEvent")
    op.drop_index("ix_InfectionEvent_admission_id", table_name="InfectionEvent")
    op.drop_table("InfectionEvent")
