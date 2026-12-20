"""Real local Git history, project access and draft/recovery semantics."""

import uuid

import pytest
from aps_app.docs_sync.git import GitBook

from .test_project_http import clients as clients  # noqa: PLC0414


@pytest.fixture(autouse=True)
def documentation_database(database, monkeypatch):
    # The shared HTTP fixture calls Database.for_root. Route it to the private
    # PostgreSQL schema when the app checker supplies one; never silently test SQLite.
    monkeypatch.setenv('APS_DATABASE_URL', database.engine.url.render_as_string(hide_password=False))


def new_project(clients):
    app, users = clients
    project = users['owner'].post('/api/v1/projects', json={'title': 'Documentation'}).json()['project_id']
    return app, users, project, '/api/v1/projects/' + project


def save(client, url, path='instrument.md', base=None, text='# Instrument\n\nText.\n', key=None, **fields):
    return client.post(url + '/docs/' + path, json={'base_commit': base, 'markdown': text, **fields},
        headers={'Idempotency-Key': key or uuid.uuid4().hex})


def test_git_save_replay_history_and_generated_contract(clients):
    app, users, project, url = new_project(clients)
    owner = users['owner']
    assert owner.get(url + '/docs').json()['head'] is None
    first = save(owner, url, key='one', subject='inspect')
    assert first.status_code == 200, first.text
    value = first.json()
    assert value['status'] == 'SAVED' and value['sync_status'] == 'PENDING'
    assert save(owner, url, key='one', subject='inspect').json()['commit'] == value['commit']
    assert save(owner, url, key='one', text='different').status_code == 409
    assert owner.get(url + '/docs').json()['sync_status'] == 'NOT_CONFIGURED'
    article = owner.get(url + '/docs/instrument.md').json()
    assert article['markdown'] == '# Instrument\n\nText.\n'
    assert article['generated_contract']['id'] == 'inspect' and not article['review_required']
    book = app.state.documentation.book(project)
    assert book.command('log', '--format=%B')[1].count('APS-Request:') == 1
    second = save(owner, url, base=value['commit'], text='# Updated\n').json()
    assert second['commit'] != value['commit']
    assert owner.get(url + '/docs/instrument.md', params={'revision': value['commit']}).json()['markdown'] == article['markdown']
    assert users['stranger'].get(url + '/docs').status_code == 404
    assert save(users['stranger'], url).status_code == 404


def test_conflict_keeps_three_versions_and_private_draft(clients):
    _, users, _, url = new_project(clients)
    owner = users['owner']
    first = save(owner, url, text='base\n').json()
    changed = save(owner, url, base=first['commit'], text='accepted\n').json()
    conflict = save(owner, url, base=first['commit'], text='my proposed text\n')
    assert conflict.status_code == 409
    assert conflict.json()['error_code'] == '0316_DOC_REVISION_CHANGED'
    draft_id = conflict.json()['draft_id']
    draft = owner.get(url + '/doc-drafts/' + draft_id).json()
    assert (draft['base'], draft['current'], draft['proposed']) == ('base\n', 'accepted\n', 'my proposed text\n')
    assert draft['current_commit'] == changed['commit']
    assert users['stranger'].get(url + '/doc-drafts/' + draft_id).status_code == 404
    assert owner.get(url + '/docs/instrument.md').json()['markdown'] == 'accepted\n'


def test_ref_updated_but_database_ack_lost_recovers_without_second_commit(clients, monkeypatch):
    app, users, _, url = new_project(clients)
    real = GitBook.publish
    def crash_after_ref(self, commit, expected):
        real(self, commit, expected)
        raise RuntimeError('simulated process crash after Git ref CAS')
    monkeypatch.setattr(GitBook, 'publish', crash_after_ref)
    with pytest.raises(RuntimeError, match='simulated process crash'):
        save(users['owner'], url, key='retry')
    monkeypatch.setattr(GitBook, 'publish', real)
    retried = save(users['owner'], url, key='retry')
    assert retried.status_code == 200 and retried.json()['status'] == 'SAVED'
    assert app.state.documentation.book(retried.request.url.path.split('/')[4]).command('rev-list', '--count', 'refs/heads/docs')[1].strip() == '1'


def test_full_read_and_docs_edit_are_both_required_and_html_is_only_data(clients):
    _, users, _, url = new_project(clients)
    owner, editor = users['owner'], users['editor']
    first = save(owner, url).json()['commit']
    assert owner.put(url + '/members/editor', json={'role': 'editor', 'read_paths': ['/items/visible'],
        'write_paths': ['/items/visible'], 'capabilities': ['read', 'docs.edit']}).status_code == 200
    assert editor.get(url + '/docs').status_code == 403
    assert save(editor, url).status_code == 403
    assert not any(row['kind'].startswith('docs.') for row in editor.get(url + '/events').json()['events'])
    assert owner.put(url + '/members/editor', json={'role': 'reader'}).status_code == 200
    assert editor.get(url + '/docs').status_code == 200
    assert save(editor, url).status_code == 403
    assert owner.put(url + '/members/editor', json={'role': 'reader', 'capabilities': ['read', 'docs.edit']}).status_code == 200
    edited = save(editor, url, base=first, text='documentation-only editor\n')
    assert edited.status_code == 200
    html = '<script>window.bad = true</script>\n[link](javascript:alert(1))\n'
    assert save(owner, url, base=edited.json()['commit'], text=html).status_code == 200
    response = owner.get(url + '/docs/instrument.md')
    assert response.json()['markdown'] == html and response.headers['content-type'].startswith('application/json')
    assert save(owner, url, path='-config.md').status_code == 400
    owner.headers.pop('x-csrf-token')
    assert save(owner, url).status_code == 403


def test_real_git_push_outage_protected_remote_and_recovery(clients, tmp_path):
    import subprocess

    from aps_app.docs_sync.sync import GitSynchronizer

    app, users, project, url = new_project(clients)
    owner = users['owner']
    local = save(owner, url, text='local first\n', key='delivered').json()['commit']
    remote = tmp_path / 'remote.git'
    subprocess.run(['git', 'init', '--bare', str(remote)], check=True, capture_output=True)
    sync = GitSynchronizer(app.state.documentation)
    configured = sync.configure(project, str(remote), allow_local=True)
    assert configured['branch'] == 'aps-docs/' + project
    assert sync.pending() == [project]
    first = sync.run(project)
    assert first['sync_status'] == 'SYNCED' and first['remote_commit'] == local
    assert sync.pending() == []
    assert sync.run(project)['sync_status'] == 'SYNCED'
    ref = 'refs/heads/' + configured['branch']
    assert subprocess.check_output(['git', '--git-dir=' + str(remote), 'rev-parse', ref], text=True).strip() == local
    # The receive-side protection hook must still run for a local transport.
    hook = remote / 'hooks/pre-receive'
    hook.write_text('#!/bin/sh\nexit 1\n')
    hook.chmod(0o700)
    changed = save(owner, url, base=local, text='accepted locally\n').json()['commit']
    refused = sync.run(project)
    assert refused['sync_status'] == 'ERROR' and refused['error_code'] == '0312_DOC_REMOTE_REJECTED'
    assert sync.pending() == [project]
    assert save(owner, url, text='local first\n', key='delivered').json()['sync_status'] == 'SYNCED'
    assert owner.get(url + '/docs/instrument.md').json()['markdown'] == 'accepted locally\n'
    assert owner.get(url + '/docs').json()['sync_status'] == 'ERROR'
    hook.unlink()
    offline = tmp_path / 'offline.git'
    remote.rename(offline)
    assert sync.run(project)['error_code'] == '0313_DOC_REMOTE_UNAVAILABLE'
    offline.rename(remote)
    assert sync.run(project)['remote_commit'] == changed
    assert owner.get(url + '/docs').json()['sync_status'] == 'SYNCED'


def test_remote_divergence_is_not_force_pushed(clients, tmp_path):
    import subprocess

    from aps_app.docs_sync.sync import GitSynchronizer

    app, users, project, url = new_project(clients)
    owner = users['owner']
    original = save(owner, url).json()['commit']
    remote = tmp_path / 'remote.git'
    subprocess.run(['git', 'init', '--bare', str(remote)], check=True, capture_output=True)
    sync = GitSynchronizer(app.state.documentation)
    config = sync.configure(project, str(remote), allow_local=True)
    assert sync.run(project)['sync_status'] == 'SYNCED'
    # A remote collaborator makes a distinct real commit; local editing proceeds.
    remote_book = GitBook(remote)
    foreign = remote_book.prepare(path='remote.md', markdown='collaborator\n', base=original,
        actor='remote-user', request_id='remote-request', subject=None)
    remote_book.command('update-ref', 'refs/heads/' + config['branch'], foreign, original)
    save(owner, url, base=original, text='local proposed followup\n')
    result = sync.run(project)
    assert result['sync_status'] == 'CONFLICT' and result['remote_commit'] == foreign
    assert sync.pending() == []
    assert subprocess.check_output(['git', '--git-dir=' + str(remote), 'rev-parse', 'refs/heads/' + config['branch']], text=True).strip() == foreign


def test_failed_git_prepare_returns_retrievable_draft_and_retry(clients, monkeypatch):
    from planner.errors import PlannerError

    _, users, _, url = new_project(clients)
    original = GitBook.prepare
    def unavailable(*args, **kwargs):
        raise PlannerError('0304_DOC_GIT_UNAVAILABLE', 'fixture unavailable')
    monkeypatch.setattr(GitBook, 'prepare', unavailable)
    failed = save(users['owner'], url, key='recover-prepare', text='my durable text\n')
    assert failed.status_code == 503 and failed.json()['error_code'] == '0304_DOC_GIT_UNAVAILABLE'
    draft = users['owner'].get(url + '/doc-drafts/' + failed.json()['draft_id']).json()
    assert draft['proposed'] == 'my durable text\n'
    monkeypatch.setattr(GitBook, 'prepare', original)
    accepted = save(users['owner'], url, key='recover-prepare', text='my durable text\n')
    assert accepted.status_code == 200 and accepted.json()['error_code'] is None


def test_search_and_contract_change_are_visible_without_rewriting_article(clients, monkeypatch):
    app, users, _, url = new_project(clients)
    owner = users['owner']
    saved = save(owner, url, subject='inspect', text='# Поворот антенны\n\nЕдиницы задаёт модель.\n').json()
    assert owner.get(url + '/docs', params={'query': 'антенны'}).json()['pages'] == ['instrument.md']
    assert owner.get(url + '/docs', params={'query': 'missing phrase'}).json()['pages'] == []
    catalogue = app.state.documentation.projects.jobs.catalogue
    contracts = catalogue.describe()
    contracts['inspect'] = {**contracts['inspect'], 'contract_version': 'different-fixture-version'}
    monkeypatch.setattr(catalogue, 'describe', lambda: contracts)
    article = owner.get(url + '/docs/instrument.md').json()
    assert article['review_required'] and article['commit'] == saved['commit']
    assert article['generated_contract']['contract_version'] == 'different-fixture-version'
