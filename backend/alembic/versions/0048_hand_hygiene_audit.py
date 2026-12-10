"""A hand hygiene audit register, so the compliance rate has a denominator (B122).

PSQ.3's infection family lists five indicators. B121 supplied the register behind
three of them (VAP, CAUTI, bloodstream infection) and the family still named two it
could not produce: surgical site infection, which divides by procedures HHMS does not
record, and hand hygiene compliance, which needs an audit of opportunities.

This is that audit. One row per observation session - ward, shift, day, the
opportunities the observer saw and how many were taken - rather than one row per
moment, because the audit is done in sessions and a per-moment table would invite an
app to invent moments nobody watched.

The counts are stored raw and the percentage is never stored: a stored percentage can
disagree with the two numbers beside it, and then the dashboard has to choose which
one to believe.

Revision ID: 0048_hand_hygiene_audit
Revises: 0047_infection_register
"""

import sqlalchemy as sa

from alembic import op

revision = "0048_hand_hygiene_audit"
down_revision = "0047_infection_register"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "HandHygieneObservation",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("ward", sa.String(length=80), nullable=False),
        sa.Column("shift", sa.String(length=16), nullable=False),
        sa.Column("observed_on", sa.DateTime(timezone=True), nullable=False),
        sa.Column("opportunities", sa.Integer(), nullable=False),
        sa.Column("compliant", sa.Integer(), nullable=False),
        sa.Column("observer_id", sa.Integer(), nullable=False),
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
            "opportunities >= 0",
            name="ck_HandHygieneObservation_opportunities_non_negative",
        ),
        sa.CheckConstraint(
            "compliant >= 0", name="ck_HandHygieneObservation_compliant_non_negative"
        ),
        sa.CheckConstraint(
            "compliant <= opportunities",
            name="ck_HandHygieneObservation_compliant_within_opportunities",
        ),
        sa.ForeignKeyConstraint(
            ["observer_id"], ["User.id"], name="fk_hand_hygiene_observation_observer"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_HandHygieneObservation"),
        sa.UniqueConstraint(
            "ward",
            "observed_on",
            "shift",
            name="uq_HandHygieneObservation_ward_observed_on_shift",
        ),
    )
    op.create_index(
        "ix_HandHygieneObservation_ward",
        "HandHygieneObservation",
        ["ward"],
        unique=False,
    )
    op.create_index(
        "ix_HandHygieneObservation_shift",
        "HandHygieneObservation",
        ["shift"],
        unique=False,
    )
    op.create_index(
        "ix_HandHygieneObservation_observed_on",
        "HandHygieneObservation",
        ["observed_on"],
        unique=False,
    )
    op.create_index(
        "ix_HandHygieneObservation_observer_id",
        "HandHygieneObservation",
        ["observer_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_HandHygieneObservation_observer_id", table_name="HandHygieneObservation"
    )
    op.drop_index(
        "ix_HandHygieneObservation_observed_on", table_name="HandHygieneObservation"
    )
    op.drop_index(
        "ix_HandHygieneObservation_shift", table_name="HandHygieneObservation"
    )
    op.drop_index("ix_HandHygieneObservation_ward", table_name="HandHygieneObservation")
    op.drop_table("HandHygieneObservation")
