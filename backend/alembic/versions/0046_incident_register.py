"""Add the patient-safety incident register (NABH PSQ.1) and its permissions.

`docs/NABH-MAPPING.md` has carried PSQ.1 as `absent` - "Not implemented" - since the
mapping was written, and `app/core/psq3.py` names the same missing thing twice. This
migration creates the table the register needs, so the row can be answered with code
instead of a promise.

It is deliberately not the pharmacovigilance table. An adverse drug event is a duty
to the NCH under regulation 37 with its own reporting clock; an incident is what the
hospital does about a fall, a wrong-patient sample or a near-miss. Merging them would
make both counts wrong.

Three permission codes come with it, and the split is the point: recording is what a
ward nurse does at 3am, and reviewing is what a superintendent answers for at the
next meeting.

Revision ID: 0046_incident_register
Revises: 0045_report_permissions
"""

from alembic import op
import sqlalchemy as sa

revision = "0046_incident_register"
down_revision = "0045_report_permissions"
branch_labels = None
depends_on = None

NEW_PERMISSIONS = (
    (
        "incidents.read",
        "View the incident register",
        "Read patient-safety incidents, near-misses and their reviews.",
    ),
    (
        "incidents.write",
        "Record an incident",
        "Record an incident or a near-miss as it was seen.",
    ),
    (
        "incidents.review",
        "Review and close incidents",
        "Review an incident, record what was learned and close it. Separated from "
        "incidents.write because the person who saw it is not always the person who "
        "answers for it.",
    ),
)

#: Who gets what. The person who records is not always the person who reviews, so
#: the medical officer records and the superintendent reviews.
GRANTS = {
    "incidents.read": ("medical superintendent", "medical officer", "auditor", "medical records"),
    "incidents.write": ("medical officer",),
    "incidents.review": ("medical superintendent",),
}

ALL_ACCESS_ROLES = ("administrator", "hospital administrator", "super administrator")


def _permission_id(bind, code: str) -> int:
    row = bind.execute(
        sa.text('SELECT id FROM "Permission" WHERE code = :code'), {"code": code}
    ).fetchone()
    if row is not None:
        return row[0]
    bind.execute(
        sa.text(
            'INSERT INTO "Permission" (name, code, module, description, is_active) '
            "VALUES (:name, :code, 'incidents', :description, 1)"
        ),
        {"name": code, "code": code, "description": ""},
    )
    return bind.execute(
        sa.text('SELECT id FROM "Permission" WHERE code = :code'), {"code": code}
    ).fetchone()[0]


def _grant(bind, role_name: str, permission_id: int) -> None:
    role = bind.execute(
        sa.text('SELECT id FROM "Role" WHERE lower(role_name) = :name'), {"name": role_name}
    ).fetchone()
    if role is None:
        return
    exists = bind.execute(
        sa.text('SELECT 1 FROM "RolePermission" WHERE role_id = :r AND permission_id = :p'),
        {"r": role[0], "p": permission_id},
    ).fetchone()
    if exists is None:
        bind.execute(
            sa.text('INSERT INTO "RolePermission" (role_id, permission_id) VALUES (:r, :p)'),
            {"r": role[0], "p": permission_id},
        )


def upgrade() -> None:
    op.create_table(
        "Incident",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("patient_id", sa.Integer(), nullable=True),
        sa.Column("incident_type", sa.String(length=40), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("location", sa.String(length=200), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("immediate_action", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="open", nullable=False),
        sa.Column("recorded_by", sa.Integer(), nullable=False),
        sa.Column("reviewed_by", sa.Integer(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.Column("closed_by", sa.Integer(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closure_notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["patient_id"],
            ["Patient.id"],
            name="fk_Incident_patient_id_Patient",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_Incident"),
    )
    op.create_index("ix_Incident_patient_id", "Incident", ["patient_id"])
    op.create_index("ix_Incident_incident_type", "Incident", ["incident_type"])
    op.create_index("ix_Incident_severity", "Incident", ["severity"])
    op.create_index("ix_Incident_occurred_at", "Incident", ["occurred_at"])
    op.create_index("ix_Incident_status", "Incident", ["status"])

    bind = op.get_bind()
    for code, name, description in NEW_PERMISSIONS:
        permission_id = _permission_id(bind, code)
        bind.execute(
            sa.text('UPDATE "Permission" SET name = :n, description = :d WHERE id = :i'),
            {"n": name, "d": description, "i": permission_id},
        )
        for role_name in GRANTS[code] + ALL_ACCESS_ROLES:
            _grant(bind, role_name, permission_id)


def downgrade() -> None:
    bind = op.get_bind()
    for code, _name, _description in NEW_PERMISSIONS:
        row = bind.execute(
            sa.text('SELECT id FROM "Permission" WHERE code = :code'), {"code": code}
        ).fetchone()
        if row is None:
            continue
        bind.execute(
            sa.text('DELETE FROM "RolePermission" WHERE permission_id = :p'), {"p": row[0]}
        )
        bind.execute(sa.text('DELETE FROM "Permission" WHERE id = :p'), {"p": row[0]})

    op.drop_index("ix_Incident_status", table_name="Incident")
    op.drop_index("ix_Incident_occurred_at", table_name="Incident")
    op.drop_index("ix_Incident_severity", table_name="Incident")
    op.drop_index("ix_Incident_incident_type", table_name="Incident")
    op.drop_index("ix_Incident_patient_id", table_name="Incident")
    op.drop_table("Incident")
