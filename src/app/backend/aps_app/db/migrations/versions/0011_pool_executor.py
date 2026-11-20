"""Declare pool execution boundaries without changing jobs or scientific snapshots."""

import sqlalchemy as sa
from alembic import op

revision = '0011_pool_executor'
down_revision = '0010_workspaces'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('resource_pools', sa.Column('executor', sa.Text(), nullable=False, server_default='process'))


def downgrade():
    raise RuntimeError('Restore a verified backup; do not silently remove executor restrictions')
