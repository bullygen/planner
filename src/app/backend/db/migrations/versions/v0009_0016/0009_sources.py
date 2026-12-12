"""Bind immutable source projections to the same accepted graph revision."""

import sqlalchemy as sa
from alembic import op

revision = '0009_sources'
down_revision = '0008_docs'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('experiment_revisions', sa.Column('source_refs', sa.Text(), nullable=False, server_default='{}'))


def downgrade():
    raise RuntimeError('Restore a verified backup; accepted workflow sources must not be dropped')
