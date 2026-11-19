"""Approved environment pointers and immutable catalogue/code manifests."""

import sqlalchemy as sa
from alembic import op

revision = '0006_environments'
down_revision = '0005_job_events'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('environment_manifests', sa.Column('digest', sa.Text(), primary_key=True),
                    sa.Column('document', sa.Text(), nullable=False))
    op.create_table('compute_environments', sa.Column('id', sa.Text(), primary_key=True),
        sa.Column('label', sa.Text(), nullable=False), sa.Column('manifest_digest', sa.Text(), nullable=False),
        sa.Column('revision', sa.BigInteger(), nullable=False), sa.Column('enabled', sa.Integer(), nullable=False))


def downgrade():
    raise RuntimeError('Restore a verified backup; pinned environment manifests must be retained')
