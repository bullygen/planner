"""Knowledge and MCP share the same Git head, private draft, ACL and delivery receipt."""

import hashlib

from .test_mcp import call, endpoint, rpc

__all__ = ['endpoint']


def grant(client, project, scopes, audience='aps-mcp-v1'):
    response = client.post('/api/v1/tokens', json={'project_id': project, 'scopes': scopes, 'audience': audience})
    assert response.status_code == 200, response.text
    return response.json()


def test_article_receipt_interoperates_with_the_browser_and_pinned_draft_pages(endpoint):
    app, client, project, no_docs = endpoint
    project_id = project['project_id']
    root = '/api/v1/projects/' + project_id
    writer = grant(client, project_id, ['read', 'docs.edit'])
    path = 'instrument/note.md'
    first = {'path': path, 'base_commit': None, 'subject': 'inspect', 'markdown': 'Исходник\n', 'request_key': 'article-first'}
    denied = rpc(client, no_docs, 'tools/call', {'name': 'save_project_article', 'arguments': first}).json()['result']
    assert denied['isError'] and '1509_TOKEN_SCOPE' in str(denied)
    assert not call(client, no_docs, 'search_docs', source='project')['can_edit']
    assert call(client, writer, 'search_docs', source='project')['can_edit']
    accepted = call(client, writer, 'save_project_article', **first)
    assert accepted['status'] == 'SAVED' and accepted['sync_status'] == 'PENDING'
    replay = client.post(root + '/docs/' + path, headers={'Idempotency-Key': first['request_key']},
                         json={k: first[k] for k in ('base_commit', 'subject', 'markdown')})
    assert replay.status_code == 200 and replay.json() == accepted
    book = app.state.documentation.book(project_id)
    assert book.command('rev-list', '--count', 'refs/heads/docs')[1].strip() == '1'
    article = call(client, writer, 'read_document', identifier=path, source='project', revision=accepted['commit'])
    assert article['subject']['id'] == 'inspect' and article['generated_contract']['id'] == 'inspect'
    assert article['sha256'] == hashlib.sha256(first['markdown'].encode()).hexdigest()

    updated = client.post(root + '/docs/' + path, headers={'Idempotency-Key': 'browser'},
        json={'base_commit': accepted['commit'], 'subject': 'inspect', 'markdown': 'Версия браузера\n'}).json()
    proposed = first | {'base_commit': accepted['commit'], 'markdown': '😀Мой черновик\n', 'request_key': 'conflicting-edit'}
    conflict = call(client, writer, 'save_project_article', **proposed)
    assert conflict['status'] == 'CONFLICT' and conflict['current_commit'] == updated['commit']
    assert conflict == call(client, writer, 'save_project_article', **proposed)
    def part(side, **kw):
        return call(client, writer, 'read_article_draft', draft_id=conflict['draft_id'], part=side, **kw)
    assert part('base')['content'] == first['markdown']
    page = part('proposed', limit=1)
    assert page['content'] == '😀' and page['truncated']
    assert page['content'] + part('proposed', offset=page['next_offset'])['content'] == proposed['markdown']
    assert part('current', expected_current_commit=updated['commit'])['content'] == 'Версия браузера\n'
    merged = call(client, writer, 'save_project_article', **(proposed | {
        'base_commit': updated['commit'], 'request_key': 'resolved', 'markdown': 'Общая версия\n'}))
    assert client.get(root + '/docs/' + path).json()['commit'] == merged['commit']
    stale = rpc(client, writer, 'tools/call', {'name': 'read_article_draft', 'arguments': {
        'draft_id': conflict['draft_id'], 'part': 'current', 'expected_current_commit': updated['commit']}}).json()['result']
    assert stale['isError'] and '0316_DOC_REVISION_CHANGED' in str(stale)
    assert part('proposed')['sha256'] == page['sha256']

    reader = grant(client, project_id, ['read'], 'aps-api-v1')
    view = client.get(root + '/docs', headers={'Authorization': 'Bearer ' + reader['token'], 'Cookie': ''})
    assert view.status_code == 200 and view.json()['can_edit'] is False


def test_document_only_member_and_private_draft_boundary(endpoint):
    app, client, project, _ = endpoint
    project_id = project['project_id']
    owner = app.state.auth.resolve_user('owner')['user_id']
    writer = grant(client, project_id, ['read', 'docs.edit'])
    args = {'path': 'notes.md', 'base_commit': None, 'subject': None, 'markdown': 'Первая версия', 'request_key': 'owner-doc'}
    call(client, writer, 'save_project_article', **args)
    private = call(client, writer, 'save_project_article', **(args | {'request_key': 'owner-draft', 'markdown': 'private text'}))
    assert private['status'] == 'CONFLICT'

    app.state.auth.create_user('author', 'another-account-long-password', 'viewer')
    author = app.state.auth.resolve_user('author')['user_id']
    app.state.project_service.set_member(project_id, owner, author, role='reader', capabilities=['read', 'docs.edit'])
    login = client.post('/api/session/login', json={'username': 'author', 'password': 'another-account-long-password'}).json()
    client.headers['x-csrf-token'] = login['csrf_token']
    token = grant(client, project_id, ['read', 'docs.edit'])
    hidden = rpc(client, token, 'tools/call', {'name': 'read_article_draft',
        'arguments': {'draft_id': private['draft_id'], 'part': 'proposed'}}).json()['result']
    assert hidden['isError'] and '0307_DOC_NOT_FOUND' in str(hidden) and 'private text' not in str(hidden)
    base = call(client, token, 'search_docs', source='project')['head']
    assert call(client, token, 'save_project_article', **(args | {'base_commit': base, 'request_key':'document-only'}))['status'] == 'SAVED'
    assert call(client, token, 'inspect_project')['access']['capabilities'] == ['docs.edit', 'read']

    app.state.project_service.set_member(project_id, owner, author, role='reader',
                                         capabilities=['read','docs.edit'], read_paths=['/items/visible'])
    assert rpc(client, token, 'tools/list').status_code == 401
    partial = grant(client, project_id, ['read','docs.edit'])
    for name, data in [('search_docs', {'source':'project'}), ('save_project_article', args)]:
        denied = rpc(client, partial, 'tools/call', {'name': name, 'arguments': data}).json()['result']
        assert denied['isError'] and '0302_DOC_FULL_READ_REQUIRED' in str(denied)


def test_history_pages_include_subject_only_commits_and_keep_their_git_anchor(endpoint, tmp_path):
    import subprocess

    from aps_app.docs_sync.sync import GitSynchronizer

    app, client, project, _ = endpoint
    project_id = project['project_id']
    writer = grant(client, project_id, ['read', 'docs.edit'])
    path = 'antenna/scan.md'
    def save(key, base, subject, page=path):
        return call(client, writer, 'save_project_article', path=page, base_commit=base, subject=subject,
                    markdown='Одинаковый текст.\n', request_key=key)['commit']
    assert not call(client, writer, 'article_history', path=path)['versions']
    first = save('first', None, 'inspect')
    second = save('bind-schedule', first, 'schedule')
    third = save('another-page', second, None, page='antenna/scan-extra.md')
    pinned = call(client, writer, 'article_history', path=path, limit=1)
    assert pinned['head'] == pinned['revision'] == third and pinned['next_offset'] == 1
    newest, = pinned['versions']
    assert newest['commit'] == second and newest['sync_status'] == 'PENDING'
    assert newest['author'] == app.state.auth.resolve_user('owner')['user_id']
    fourth = save('clear-link', third, None)
    prior = call(client, writer, 'article_history', path=path, revision=third, offset=pinned['next_offset'], limit=1)
    assert prior['head'] == fourth and prior['revision'] == third and prior['next_offset'] is None
    assert [row['commit'] for row in prior['versions']] == [first]
    response = client.get('/api/v1/projects/' + project_id + '/doc-history', params={'path':path,'revision':third,'offset':1,'limit':1})
    assert response.json() == prior
    assert call(client, writer, 'read_document', source='project', identifier=path, revision=second)['subject']['id'] == 'schedule'

    remote = tmp_path / 'book.git'
    subprocess.run(['git','init','--bare',str(remote)], capture_output=True, check=True)
    sync = GitSynchronizer(app.state.documentation)
    sync.configure(project_id, str(remote), allow_local=True)
    synced = sync.run(project_id)
    assert synced['sync_status'] == 'SYNCED' and synced['remote_commit'] == fourth
    rows = call(client, writer, 'article_history', path=path)['versions']
    assert [r['commit'] for r in rows] == [fourth, second, first]
    assert all(r['sync_status'] == 'SYNCED' for r in rows)
