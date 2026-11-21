"""Keep the CAS identity of the native inputs accepted with a revision."""
import sqlalchemy as sa
from alembic import op

revision = '0023_revision_model_inputs'
down_revision = '0022_portable_storage'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('experiment_revisions', sa.Column('model_inputs_ref', sa.Text()))


def downgrade():
    op.drop_column('experiment_revisions', 'model_inputs_ref')
