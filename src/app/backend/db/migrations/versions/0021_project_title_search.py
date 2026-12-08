"""Keep Unicode title lookup independent of the database's operating-system locale."""

import sqlalchemy as sa
from alembic import op

revision = '0021_project_title_search'
down_revision = '0020_project_inputs'
branch_labels = None
depends_on = None


def upgrade():
    projects = sa.table('service_projects', sa.column('id'), sa.column('title'), sa.column('title_folded'))
    op.add_column(projects.name, sa.Column('title_folded', sa.Text(), nullable=False, server_default=''))
    connection = op.get_bind()
    cursor = None
    while True:
        query = sa.select(projects.c.id, projects.c.title).order_by(projects.c.id).limit(256)
        if cursor is not None:
            query = query.where(projects.c.id > cursor)
        rows = connection.execute(query).all()
        if not rows:
            break
        connection.execute(projects.update().where(projects.c.id == sa.bindparam('project_key'))
                           .values(title_folded=sa.bindparam('folded')),
                           [{'project_key': key, 'folded': title.casefold()} for key, title in rows])
        cursor = rows[-1].id


def downgrade():
    op.drop_column('service_projects', 'title_folded')
