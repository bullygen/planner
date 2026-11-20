"""Retain mutation receipts in existing branches and drafts; preserve old rows."""

import sqlalchemy as sa
from alembic import op

revision = '0012_revision_receipts'
down_revision = '0011_pool_executor'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('project_branches', sa.Column('base_revision', sa.Text()))
    op.add_column('project_branches', sa.Column('request_key', sa.Text()))
    op.create_index('ix_branch_request_key', 'project_branches', ['project_id', 'owner', 'request_key'], unique=True)
    for name in ('request_key', 'request_hash', 'response'):
        op.add_column('project_drafts', sa.Column(name, sa.Text()))
    op.create_index('ix_configuration_request_key', 'project_drafts', ['project_id', 'user_id', 'request_key'], unique=True)


def downgrade():
    raise RuntimeError('Restore a verified backup; mutation receipts must not be dropped')
