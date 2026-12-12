"""Tie network idempotency to the existing queue and immutable revision."""

import sqlalchemy as sa
from alembic import op

revision = '0003_submissions'
down_revision = '0002_projects'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('project_submissions', sa.Column('project_id', sa.Text(), primary_key=True),
        sa.Column('user_id', sa.Text(), primary_key=True), sa.Column('request_key', sa.Text(), primary_key=True),
        sa.Column('request_hash', sa.Text(), nullable=False), sa.Column('job_id', sa.Text(), nullable=False, unique=True),
        sa.Column('branch_id', sa.Text(), nullable=False), sa.Column('revision', sa.Text(), nullable=False))


def downgrade():
    raise RuntimeError('Restore a verified backup; network command identities must not be discarded')
