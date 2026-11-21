"""Durable cross-project copy receipts; explicit permission on the source."""

import json
import sqlalchemy as sa
from alembic import op

revision = '0018_project_forks'
down_revision = '0017_project_visibility'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('project_forks', sa.Column('source', sa.Text(), primary_key=True),
        sa.Column('actor', sa.Text(), primary_key=True), sa.Column('request_key', sa.Text(), primary_key=True),
        sa.Column('source_revision', sa.Text(), nullable=False), sa.Column('target', sa.Text(), nullable=False, unique=True),
        sa.Column('revision', sa.Text()))
    connection = op.get_bind()
    owners = connection.execute(sa.text('SELECT m.project_id, m.user_id, m.policy FROM project_members m '
        'JOIN service_projects p ON m.project_id=p.id AND m.user_id=p.owner')).mappings()
    for row in owners:
        policy = json.loads(row['policy'])
        policy['capabilities'] = sorted(set(policy['capabilities']) | {'fork.project'})
        connection.execute(sa.text('UPDATE project_members SET policy=:policy WHERE project_id=:project AND user_id=:actor'),
            {'policy': json.dumps(policy), 'project': row['project_id'], 'actor': row['user_id']})


def downgrade():
    raise RuntimeError('Restore a verified backup to preserve fork ownership and receipts')
