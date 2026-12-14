"""A medical document can hold its own text, so it can be searched (P1-12).

`MedicalDocument` stores a title and a file path. That is enough to find a document
if you already know which patient and which year, and useless for the question an
MRD clerk actually asks: *which file mentions the histopathology report from
March?* Until now the answer was "open them one at a time".

This adds `content_text` — the extracted text of the document, nullable because
most documents in a live hospital are scans that nothing has read yet. Nullable is
the honest shape: an empty string would claim "this document says nothing", which
is a different and false statement, and the search treats the two differently.

There is deliberately **no index**. SQLite's LIKE cannot use one for a leading
wildcard, so an index here would be a false promise of speed; the search is a scan
over a column that is mostly NULL. When a hospital's corpus makes that slow, the
answer is an FTS5 virtual table over this column, not a b-tree. The threshold is
written down in `services/document_search.py` rather than guessed at.

Revision ID: 0054_medical_document_text
Revises: 0053_ssi_site_vocabulary
"""

import sqlalchemy as sa
from alembic import op

revision = "0054_medical_document_text"
down_revision = "0053_ssi_site_vocabulary"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("MedicalDocument") as batch:
        batch.add_column(sa.Column("content_text", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("MedicalDocument") as batch:
        batch.drop_column("content_text")
