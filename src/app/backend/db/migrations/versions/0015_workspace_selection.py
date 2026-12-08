"""Keep an optional pointer to the user's last explicitly shared IDE selection."""

import sqlalchemy as sa
from alembic import op

revision = '0015_workspace_selection'
down_revision = '0014_prepared_sources'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('code_workspaces', sa.Column('selection_id', sa.Text(), nullable=True))


def downgrade():
    op.drop_column('code_workspaces', 'selection_id')
