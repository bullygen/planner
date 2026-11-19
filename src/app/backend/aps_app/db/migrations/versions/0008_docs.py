"""Durable documentation drafts, Git publication intents and synchronization outbox."""

import sqlalchemy as sa
from alembic import op

revision = '0008_docs'
down_revision = '0007_resources'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('doc_requests', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('project_id', sa.Text(), nullable=False), sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('request_key', sa.Text(), nullable=False), sa.Column('request_hash', sa.Text(), nullable=False),
        sa.Column('payload', sa.Text(), nullable=False), sa.Column('status', sa.Text(), nullable=False),
        sa.Column('commit_sha', sa.Text()), sa.Column('sync_status', sa.Text(), nullable=False),
        sa.Column('error_code', sa.Text()), sa.Column('created_at', sa.Float(), nullable=False))
    op.create_index('ix_doc_request_key', 'doc_requests', ['project_id', 'user_id', 'request_key'], unique=True)
    op.create_table('doc_remotes', sa.Column('project_id', sa.Text(), primary_key=True),
        sa.Column('url', sa.Text(), nullable=False), sa.Column('branch', sa.Text(), nullable=False),
        sa.Column('revision', sa.BigInteger(), nullable=False), sa.Column('allow_local', sa.Integer(), nullable=False),
        sa.Column('synced_head', sa.Text()))


def downgrade():
    raise RuntimeError('Restore a verified backup; documentation history must not be dropped')
