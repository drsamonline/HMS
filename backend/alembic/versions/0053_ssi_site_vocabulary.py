"""A surgical site infection is a site the register can record (B127).

B126 gave the infection family the denominator a surgical site infection divides by -
`theatre_cases`, the operations that actually ran - and left the family saying, in its
own words, that `InfectionEvent.site` had no `ssi` value. This migration closes the
vocabulary at the database, so the site is recordable and no string that no rate
selects can be written into the register.

SQLite cannot add a CHECK constraint in place, so the table is rebuilt in batch mode.
The rebuild is given an explicit definition of the table as 0047 created it
(`copy_from`) rather than reflecting it, because reflection on SQLite does not carry
constraint names: the unique key, the two foreign keys, the primary key and all four
indexes would come back unnamed or missing, and a schema that drifts from the model is
the failure this repository keeps writing checks for.

Revision ID: 0053_ssi_site_vocabulary
Revises: 0052_theatre_list
"""

import sqlalchemy as sa
from alembic import op

revision = "0053_ssi_site_vocabulary"
down_revision = "0052_theatre_list"
branch_labels = None
depends_on = None

#: The four sites the register accepts. SSI was the one B121 deliberately left out.
_SITES = "'vap', 'cauti', 'bsi', 'ssi'"


def _table(*, with_check: bool) -> sa.Table:
    """`InfectionEvent` as 0047 created it, optionally carrying the site check.

    Declared here rather than reflected so the batch rebuild keeps every name: the
    unique key, the foreign keys, the primary key and the four indexes. The check is
    excluded from the source definition because it is the operation being performed -
    declaring it in both places stores it twice.
    """

    table = sa.Table(
        "InfectionEvent",
        sa.MetaData(),
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("admission_id", sa.Integer(), nullable=False),
        sa.Column("site", sa.String(length=16), nullable=False),
        sa.Column("organism", sa.String(length=120), nullable=True),
        sa.Column("onset_date", sa.DateTime(timezone=True), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["admission_id"], ["Admission.id"], name="fk_infection_event_admission"
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by"], ["User.id"], name="fk_infection_event_recorded_by"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_InfectionEvent"),
        sa.UniqueConstraint(
            "admission_id",
            "site",
            "onset_date",
            name="uq_InfectionEvent_admission_id_site_onset_date",
        ),
    )
    sa.Index("ix_InfectionEvent_admission_id", table.c.admission_id)
    sa.Index("ix_InfectionEvent_site", table.c.site)
    sa.Index("ix_InfectionEvent_onset_date", table.c.onset_date)
    sa.Index("ix_InfectionEvent_recorded_by", table.c.recorded_by)
    if with_check:
        # Appended rather than constructed inline: a SchemaItem built outside a Table
        # is not attached to it, and the batch rebuild would then silently omit it.
        table.append_constraint(
            sa.CheckConstraint(f"site IN ({_SITES})", name="ck_InfectionEvent_site_known")
        )
    return table


def upgrade() -> None:
    # The source definition is the table WITHOUT the new check - the constraint is the
    # operation this migration performs, and declaring it twice stores it twice.
    with op.batch_alter_table(
        "InfectionEvent", copy_from=_table(with_check=False)
    ) as batch_op:
        # Bare name: the metadata naming convention prefixes ``ck_InfectionEvent_``,
        # exactly as it does for the model's own ``site_known``.
        batch_op.create_check_constraint("site_known", f"site IN ({_SITES})")


def downgrade() -> None:
    with op.batch_alter_table(
        "InfectionEvent", copy_from=_table(with_check=True)
    ) as batch_op:
        batch_op.drop_constraint("site_known", type_="check")
