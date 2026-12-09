"""A daily device census, so the infection denominators can be counted (B120).

VAP, CAUTI and bloodstream-infection rates are reported per 1,000 device-days. Until a
day on a device could be recorded, those rates had no denominator and the PSQ.3
infection family said so in words. `patient_days` supplied the bed-day denominator;
this supplies the device one.

The table is a **census**, not an event log: one row per admission per day, with a flag
per device. A row with all three flags false is a real and useful fact - the census was
kept and the patient was on nothing - and it is what lets "nobody was on a ventilator"
be told apart from "nobody counted".

Revision ID: 0046_device_day_census
Revises: 0045_report_permissions
"""

from alembic import op
import sqlalchemy as sa

revision = "0046_device_day_census"
down_revision = "0045_report_permissions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "DeviceDay",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("admission_id", sa.Integer(), nullable=False),
        sa.Column("census_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ventilator", sa.Boolean(), server_default="0", nullable=False),
        sa.Column("urinary_catheter", sa.Boolean(), server_default="0", nullable=False),
        sa.Column("central_line", sa.Boolean(), server_default="0", nullable=False),
        sa.Column("recorded_by", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["admission_id"], ["Admission.id"], name="fk_device_day_admission"
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by"], ["User.id"], name="fk_device_day_recorded_by"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_DeviceDay"),
        sa.UniqueConstraint(
            "admission_id", "census_date", name="uq_DeviceDay_admission_id_census_date"
        ),
    )
    op.create_index(
        "ix_DeviceDay_admission_id", "DeviceDay", ["admission_id"], unique=False
    )
    op.create_index("ix_DeviceDay_census_date", "DeviceDay", ["census_date"], unique=False)
    op.create_index("ix_DeviceDay_recorded_by", "DeviceDay", ["recorded_by"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_DeviceDay_recorded_by", table_name="DeviceDay")
    op.drop_index("ix_DeviceDay_census_date", table_name="DeviceDay")
    op.drop_index("ix_DeviceDay_admission_id", table_name="DeviceDay")
    op.drop_table("DeviceDay")
