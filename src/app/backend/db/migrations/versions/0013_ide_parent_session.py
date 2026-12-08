"""IDE credentials depend on a live browser login; ordinary SDK tokens do not."""

import sqlalchemy as sa
from alembic import op

revision = '0013_ide_parent_session'
down_revision = '0012_revision_receipts'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('auth_tokens', sa.Column('parent_session_hash', sa.Text()))


def downgrade():
    raise RuntimeError('Restore a verified backup; dropping IDE session binding is unsafe')
