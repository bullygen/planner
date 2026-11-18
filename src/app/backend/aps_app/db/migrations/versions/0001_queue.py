"""Preserve the existing queue tables and add a separate lease generation ledger."""

from alembic import op
import sqlalchemy as sa

revision = '0001_queue'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    present = set(sa.inspect(op.get_bind()).get_table_names())
    if 'jobs' not in present:
        op.create_table('jobs',
            sa.Column('id', sa.Text(), primary_key=True), sa.Column('project_id', sa.Text(), nullable=False),
            sa.Column('operation', sa.Text(), nullable=False), sa.Column('object_name', sa.Text(), nullable=False),
            sa.Column('attributes', sa.Text(), nullable=False), sa.Column('owner', sa.Text(), nullable=False),
            sa.Column('status', sa.Text(), nullable=False), sa.Column('requested', sa.Text()), sa.Column('token', sa.Text()),
            sa.Column('progress', sa.Text(), nullable=False), sa.Column('error', sa.Text()),
            sa.Column('created_at', sa.Text(), nullable=False), sa.Column('updated_at', sa.Text(), nullable=False),
            sa.Column('fingerprint', sa.Text(), nullable=False), sa.Column('result_name', sa.Text()), sa.Column('pid', sa.Integer()))
    if 'job_execution' not in present:
        op.create_table('job_execution', sa.Column('job_id', sa.Text(), primary_key=True),
                        sa.Column('execution_kind', sa.Text(), nullable=False),
                        sa.CheckConstraint("execution_kind IN ('worker','trainer')"))
    if 'job_envelopes' not in present:
        op.create_table('job_envelopes', sa.Column('job_id', sa.Text(), primary_key=True),
                        sa.Column('sha256', sa.Text(), nullable=False), sa.Column('idempotency_key', sa.Text(), nullable=False))
    if 'job_leases' not in present:
        op.create_table('job_leases', sa.Column('job_id', sa.Text(), primary_key=True),
                        sa.Column('generation', sa.BigInteger(), nullable=False),
                        sa.Column('deadline', sa.Float()), sa.Column('heartbeat', sa.Float()))
    indexes = {index['name'] for index in sa.inspect(op.get_bind()).get_indexes('jobs')}
    if 'jobs_dispatch' not in indexes:
        op.create_index('jobs_dispatch', 'jobs', ['status', 'created_at'])


def downgrade():
    # Returning to the old executable is safe with extra tables present. Dropping
    # lease history would permit reuse of an old fencing generation.
    raise RuntimeError('Restore a verified metadata backup for a schema rollback; lease history is retained')
