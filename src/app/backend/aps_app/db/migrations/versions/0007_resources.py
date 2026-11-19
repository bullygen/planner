"""Capacity reservations remain held until the executor is confirmed stopped."""

import sqlalchemy as sa
from alembic import op

revision = '0007_resources'
down_revision = '0006_environments'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('job_leases', sa.Column('executor_stopped_at', sa.Text()))
    op.add_column('job_leases', sa.Column('stop_receipt', sa.Text()))
    control = op.create_table('resource_control', sa.Column('id', sa.Integer(), primary_key=True))
    op.bulk_insert(control, [{'id': 1}])
    op.create_table('resource_pools', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('revision', sa.BigInteger(), nullable=False), sa.Column('enabled', sa.Integer(), nullable=False),
        sa.Column('capacity', sa.Text(), nullable=False), sa.Column('kinds', sa.Text(), nullable=False),
        sa.Column('environments', sa.Text(), nullable=False))
    op.create_table('resource_quotas', sa.Column('scope', sa.Text(), primary_key=True),
        sa.Column('subject', sa.Text(), primary_key=True), sa.Column('revision', sa.BigInteger(), nullable=False),
        sa.Column('capacity', sa.Text(), nullable=False))
    op.create_table('job_resource_requests', sa.Column('job_id', sa.Text(), primary_key=True),
        sa.Column('document', sa.Text(), nullable=False))
    op.create_table('resource_reservations', sa.Column('job_id', sa.Text(), primary_key=True),
        sa.Column('generation', sa.BigInteger(), primary_key=True), sa.Column('pool_id', sa.Text(), nullable=False),
        sa.Column('pool_revision', sa.BigInteger(), nullable=False), sa.Column('owner', sa.Text(), nullable=False),
        sa.Column('project_id', sa.Text(), nullable=False), sa.Column('cpu_count', sa.BigInteger(), nullable=False),
        sa.Column('rss_bytes', sa.BigInteger(), nullable=False), sa.Column('created_at', sa.Text(), nullable=False),
        sa.Column('released_at', sa.Text()), sa.Column('stop_receipt', sa.Text()))
    op.create_index('ix_reservations_pool', 'resource_reservations', ['pool_id', 'released_at'])
    op.create_table('resource_waits', sa.Column('job_id', sa.Text(), primary_key=True),
        sa.Column('reason', sa.Text(), nullable=False), sa.Column('checked_at', sa.Float(), nullable=False))


def downgrade():
    raise RuntimeError('Restore a verified backup; active resource reservations must not be dropped')
