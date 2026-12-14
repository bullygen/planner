"""Track currently open project tabs separately from authentication."""
import sqlalchemy as sa
from alembic import op

revision = '0025_session_projects'
down_revision = '0024_input_generation'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('session_projects',
        sa.Column('session', sa.Text(), sa.ForeignKey('auth_sessions.token_hash', ondelete='CASCADE'), primary_key=True),
        sa.Column('tab', sa.Text(), primary_key=True),
        sa.Column('project_id', sa.Text(), nullable=False),
        sa.Column('expires', sa.Float(), nullable=False))


def downgrade():
    op.drop_table('session_projects')
