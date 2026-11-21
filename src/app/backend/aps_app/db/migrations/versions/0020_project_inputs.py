"""Index only intentionally uploaded scientific input files."""

import sqlalchemy as sa
from alembic import op

revision = '0020_project_inputs'
down_revision = '0019_project_reviews'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('project_inputs', sa.Column('project_id', sa.Text(), primary_key=True), sa.Column('sha256', sa.Text(), primary_key=True),
        sa.Column('filename', sa.Text(), nullable=False), sa.Column('reference', sa.Text(), nullable=False),
        sa.Column('created_by', sa.Text(), nullable=False))


def downgrade():
    raise RuntimeError('Restore a verified backup to preserve input file receipts')
