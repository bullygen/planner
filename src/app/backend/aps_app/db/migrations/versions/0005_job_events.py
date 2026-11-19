"""State versions, command receipts and an atomic queue-notification outbox."""

import sqlalchemy as sa
from alembic import op

revision = '0005_job_events'
down_revision = '0004_accounts'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('job_execution', sa.Column('version', sa.BigInteger(), nullable=False, server_default='0'))
    op.add_column('project_events', sa.Column('run_id', sa.Text()))
    op.add_column('project_events', sa.Column('entity_ref', sa.Text()))
    op.add_column('project_events', sa.Column('payload', sa.Text(), nullable=False, server_default='{}'))
    op.create_table('job_notifications', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('project_id', sa.Text(), nullable=False), sa.Column('job_id', sa.Text(), nullable=False),
        sa.Column('version', sa.BigInteger(), nullable=False), sa.Column('branch_id', sa.Text(), nullable=False),
        sa.Column('revision', sa.Text(), nullable=False), sa.Column('status', sa.Text(), nullable=False),
        sa.Column('requested', sa.Text()))
    op.create_index('job_notifications_project', 'job_notifications', ['project_id', 'job_id', 'version'], unique=True)
    op.create_table('job_commands', sa.Column('project_id', sa.Text(), primary_key=True),
        sa.Column('user_id', sa.Text(), primary_key=True), sa.Column('request_key', sa.Text(), primary_key=True),
        sa.Column('request_hash', sa.Text(), nullable=False), sa.Column('job_id', sa.Text(), nullable=False),
        sa.Column('response', sa.Text(), nullable=False))


def downgrade():
    raise RuntimeError('Restore a verified backup; command receipts and state versions must be retained')
