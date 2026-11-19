"""Add service references, ACL and drafts without rewriting MSB project files."""

import sqlalchemy as sa
from alembic import op

revision = '0002_projects'
down_revision = '0001_queue'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('service_projects', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('title', sa.Text(), nullable=False), sa.Column('owner', sa.Text(), nullable=False),
        sa.Column('event_cursor', sa.BigInteger(), nullable=False), sa.Column('ready', sa.Integer(), nullable=False))
    op.create_table('project_members', sa.Column('project_id', sa.Text(), primary_key=True),
        sa.Column('user_id', sa.Text(), primary_key=True), sa.Column('policy', sa.Text(), nullable=False))
    op.create_table('project_branches', sa.Column('project_id', sa.Text(), primary_key=True),
        sa.Column('id', sa.Text(), primary_key=True), sa.Column('head_revision', sa.Text(), nullable=False),
        sa.Column('owner', sa.Text(), nullable=False), sa.Column('protected', sa.Integer(), nullable=False))
    op.create_table('experiment_revisions', sa.Column('project_id', sa.Text(), primary_key=True),
        sa.Column('id', sa.Text(), primary_key=True), sa.Column('parent_id', sa.Text()),
        sa.Column('author', sa.Text(), nullable=False), sa.Column('snapshot_ref', sa.Text(), nullable=False),
        sa.Column('journal_ref', sa.Text()), sa.Column('fingerprint', sa.Text(), nullable=False),
        sa.Column('created_at', sa.Text(), nullable=False))
    op.create_table('project_drafts', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('project_id', sa.Text(), nullable=False), sa.Column('branch_id', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False), sa.Column('base_revision', sa.Text(), nullable=False),
        sa.Column('payload', sa.Text(), nullable=False), sa.Column('status', sa.Text(), nullable=False),
        sa.Column('error_code', sa.Text()))
    op.create_table('project_events', sa.Column('project_id', sa.Text(), primary_key=True),
        sa.Column('cursor', sa.BigInteger(), primary_key=True), sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('branch_id', sa.Text()), sa.Column('revision', sa.Text()))


def downgrade():
    raise RuntimeError('Restore a verified backup; do not discard project ACL and revision history')
