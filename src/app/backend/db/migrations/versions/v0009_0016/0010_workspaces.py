"""Private Git code heads and durable edits; no new scientific data ontology."""

import sqlalchemy as sa
from alembic import op

revision = '0010_workspaces'
down_revision = '0009_sources'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('code_workspaces', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('project_id', sa.Text(), nullable=False), sa.Column('branch_id', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False), sa.Column('base_revision', sa.Text(), nullable=False),
        sa.Column('head_commit', sa.Text(), nullable=False), sa.Column('version', sa.BigInteger(), nullable=False),
        sa.Column('graph_name', sa.Text(), nullable=False), sa.Column('applied_revision', sa.Text(), nullable=False),
        sa.Column('applied_source_hash', sa.Text(), nullable=False), sa.Column('created_at', sa.Float(), nullable=False),
        sa.Column('updated_at', sa.Float(), nullable=False))
    op.create_index('ix_workspace_owner_branch', 'code_workspaces', ['project_id', 'branch_id', 'user_id'], unique=True)
    op.create_table('workspace_requests', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('workspace_id', sa.Text(), nullable=False), sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('request_key', sa.Text(), nullable=False), sa.Column('request_hash', sa.Text(), nullable=False),
        sa.Column('payload', sa.Text(), nullable=False), sa.Column('status', sa.Text(), nullable=False),
        sa.Column('response', sa.Text()), sa.Column('created_at', sa.Float(), nullable=False))
    op.create_index('ix_workspace_request_key', 'workspace_requests', ['workspace_id', 'user_id', 'request_key'], unique=True)
    op.create_table('workspace_runs', sa.Column('job_id', sa.Text(), primary_key=True),
        sa.Column('workspace_id', sa.Text(), nullable=False), sa.Column('code_commit', sa.Text(), nullable=False),
        sa.Column('source_ref', sa.Text(), nullable=False))


def downgrade():
    raise RuntimeError('Restore a verified backup; workspace history and code provenance must not be dropped')
