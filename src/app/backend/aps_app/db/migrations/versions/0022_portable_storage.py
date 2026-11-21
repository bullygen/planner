"""Installation-owned state for portable SQLite storage."""
import sqlalchemy as sa
from alembic import op

revision = '0022_portable_storage'
down_revision = '0021_project_title_search'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('auth_control', sa.Column('local_key', sa.LargeBinary()))
    settings = op.create_table('installation_settings', sa.Column('name', sa.Text(), primary_key=True),
                               sa.Column('value', sa.Text()))
    op.bulk_insert(settings, [{'name': 'resource-policy', 'value': None}])


def downgrade():
    op.drop_table('installation_settings')
    op.drop_column('auth_control', 'local_key')
