"""Preserve generator/RunScript origins alongside immutable input revisions."""

import sqlalchemy as sa
from alembic import op

revision = '0014_prepared_sources'
down_revision = '0013_ide_parent_session'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('experiment_revisions', sa.Column('prepared_refs', sa.Text(), nullable=False, server_default='{}'))


def downgrade():
    raise RuntimeError('Restore a verified backup; dropping prepared input origins loses provenance')
