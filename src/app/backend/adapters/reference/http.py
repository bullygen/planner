"""Reference data stays outside public static assets and requires project access."""

from pathlib import PurePosixPath
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import Response

from aps_app.projects.access import require
from aps_app.adapters.reference.book import ReferenceBook


def install_routes(app, projects, authorize):
    book = ReferenceBook()
    app.state.reference_book = book

    def access(project, request):
        actor = authorize(request, capability='read')['user_id']
        with projects.database.transaction() as connection:
            _, policy = projects._access(connection, project, actor)
            require(policy, 'read')

    @app.get('/api/v1/projects/{project_id}/reference')
    def index(project_id: str, request: Request, query: str = '', book_name: str | None = None, offset: int = 0, limit: int = 100):
        access(project_id, request)
        return book.index(query=query, book=book_name, offset=offset, limit=limit)

    @app.get('/api/v1/projects/{project_id}/reference/document')
    def document(project_id: str, request: Request, id: str, snapshot: str | None = None):
        access(project_id, request)
        return book.read(id, snapshot=snapshot)

    @app.get('/api/v1/projects/{project_id}/reference/download')
    def download(project_id: str, request: Request, id: str, snapshot: str | None = None):
        access(project_id, request)
        row = book.read(id, snapshot=snapshot)
        return Response(row['content'].encode('utf-8'), media_type='text/plain; charset=utf-8', headers={
            'Content-Disposition': "attachment; filename*=UTF-8''" + quote(PurePosixPath(id).name),
            'X-Content-SHA256': row['sha256']})
