"""Pinned proposals and owner decisions for the protected project branch."""

import sqlalchemy as sa
from alembic import op

revision = '0019_project_reviews'
down_revision = '0018_project_forks'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('project_reviews', sa.Column('id', sa.Text(), primary_key=True),
        *[sa.Column(key, sa.Text(), nullable=False) for key in
          ('project_id', 'author', 'source_branch', 'source_revision', 'base_revision', 'title', 'created_at', 'status')],
        *[sa.Column(key, sa.Text()) for key in
          ('reviewer', 'decided_at', 'decision_note', 'decision_hash', 'target_revision', 'result_revision')])
    op.create_index('ix_review_project', 'project_reviews', ['project_id', 'created_at'])


def downgrade():
    raise RuntimeError('Restore a verified backup to preserve review history')
