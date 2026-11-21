"""Private model conversation metadata and bounded turns. Scientific jobs remain in the queue."""

import sqlalchemy as sa
from alembic import op

revision = '0016_agent_chats'
down_revision = '0015_workspace_selection'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('agent_chats', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('project_id', sa.Text(), nullable=False), sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('branch_id', sa.Text(), nullable=False), sa.Column('settings', sa.Text(), nullable=False),
        sa.Column('turns', sa.Text(), nullable=False), sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.Float(), nullable=False), sa.Column('expires', sa.Float(), nullable=False))
    op.create_index('ix_agent_chat_owner', 'agent_chats', ['project_id', 'user_id', 'branch_id'])


def downgrade():
    raise RuntimeError('Restore a verified backup to preserve private conversation history')
