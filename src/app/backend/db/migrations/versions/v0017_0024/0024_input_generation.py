"""Preserve registered file names when copying earlier project snapshots."""
import sqlalchemy as sa
from alembic import op

revision = '0024_input_generation'
down_revision = '0023_revision_model_inputs'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('project_inputs', sa.Column('generation', sa.Integer(), nullable=False, server_default='0'))
    op.create_index('ix_input_name', 'project_inputs', ['project_id', 'filename', 'generation'])


def downgrade():
    raise RuntimeError('Restore a backup to preserve the current input names')
