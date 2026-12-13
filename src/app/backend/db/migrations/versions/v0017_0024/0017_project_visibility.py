"""Pin an explicitly public snapshot. Existing experiments remain private."""

import sqlalchemy as sa
from alembic import op

revision = '0017_project_visibility'
down_revision = '0016_agent_chats'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('service_projects', sa.Column('public_revision', sa.Text()))
    op.add_column('service_projects', sa.Column('visibility_version', sa.BigInteger(), nullable=False, server_default='0'))


def downgrade():
    raise RuntimeError('Restore a verified backup to preserve project visibility decisions')
