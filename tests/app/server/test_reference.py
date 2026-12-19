"""Packaged source bytes and HTTP scope, with no tutorial import or execution."""

import hashlib
from pathlib import Path

import pytest
from aps_app.adapters.reference.book import ReferenceBook

from planner.errors import PlannerError

from .test_project_http import clients as clients  # noqa: PLC0414


def test_reference_bundle_preserves_all_tutorials_and_current_library_pages():
    from scripts.app.build_reference import ROOT, source_files

    book = ReferenceBook()
    public = {page.as_posix() for page in Path('docs').rglob('*.md')
              if 'agents' not in page.parts and 'personal' not in page.parts and '/sources/project/' not in page.as_posix()
              and '/sources/articles/' not in page.as_posix()}
    assert public == {name for name in book.entries if name.startswith('docs/')}
    assert book.read('README.md')['links']['LICENSE']['kind'] == 'reference'
    assert set(book.entries) == {path.relative_to(ROOT).as_posix() for path in source_files()}
    expected = {path.as_posix() for path in Path('tutorials').rglob('*.py')}
    actual = {row['id'] for row in book.index(book='tutorials', limit=200)['entries'] if row['kind'] == 'tutorial'}
    assert actual == expected and len(actual) >= 66
    assert 'tutorials/antenna/19_instruments.py' in actual
    for identifier in book.entries:
        value = book.read(identifier)
        original = Path(identifier).read_bytes()
        assert value['content'].encode() == original
        assert value['sha256'] == hashlib.sha256(original).hexdigest()
        assert value['execution_status'] == 'NOT_EXECUTED'
    assert book.read('docs/planner/TUTORIALS.md')['links']['../../tutorials/antenna/01_hierarchy.py']['id'] == 'tutorials/antenna/01_hierarchy.py'
    for i in range(1, 10):
        folder = f'tutorials/scenarios/S{i:02}'
        names = {path.name for path in Path(folder).glob('*.py')}
        assert set(book.manifest['projects'][folder]['files']) == names
        links = book.read('docs/planner/TUTORIALS.md')['links']
        for name in ('main.py', 'world.py'):
            assert links[f'../../{folder}/{name}']['id'] == f'{folder}/{name}'
    from scripts.app.build_reference import resolve_link
    for private in ('agents', 'personal'):
        assert resolve_link('docs/README.md', f'{private}/notes.md', set()) == {'kind':'unavailable'}
    assert not any(key.startswith(('docs/agents/', 'docs/personal/', '.codex/agents/'))
                   or '/sources/project/' in key or '/sources/articles/' in key for key in book.entries)


def test_search_download_and_installed_source_require_project_access(clients):
    _, users = clients
    owner = users['owner']
    project = owner.post('/api/v1/projects', json={'title': 'Reference access'}).json()['project_id']
    url = '/api/v1/projects/' + project + '/reference'
    result = owner.get(url, params={'query': 'MissionPlanner', 'book_name': 'planner'})
    assert result.status_code == 200 and result.json()['total'] > 0
    row = owner.get(url + '/document', params={'id': 'tutorials/antenna/01_hierarchy.py'}).json()
    download = owner.get(url + '/download', params={'id': row['id'], 'snapshot': row['snapshot']})
    assert download.status_code == 200 and download.content == Path(row['id']).read_bytes()
    assert download.headers['x-content-sha256'] == row['sha256']
    assert 'attachment' in download.headers['content-disposition']
    assert users['stranger'].get(url).status_code == 404
    assert users['stranger'].get(url + '/document', params={'id': row['id']}).status_code == 404
    assert owner.get('/workbench/reference_data/manifest.json').status_code == 404
    source = owner.get(url + '/document', params={'id': 'src/planner/runtime/runs/manipulator.py'})
    assert source.status_code == 200, source.text
    assert source.json()['kind'] == 'library_source' and 'class MissionPlanner' in source.json()['content']
    for identifier in ('../../AGENTS.md', '/etc/passwd', 'src/planner/../../app/pyproject.toml',
                       'docs/agents/SESSION.md', 'docs/personal/README.md', '.codex/agents/aps_research.toml'):
        assert owner.get(url + '/document', params={'id': identifier}).status_code == 404
    assert owner.get(url + '/document', params={'id': row['id'], 'snapshot': 'old'}).status_code == 409


def test_reference_payload_corruption_is_not_served(tmp_path):
    import json
    import shutil

    source = ReferenceBook()
    row = source.entries['docs/planner/README.md']
    shutil.copy2(source.root / 'manifest.json', tmp_path / 'manifest.json')
    (tmp_path / row['payload']).write_text('modified')
    with pytest.raises(PlannerError, match='REFERENCE_INTEGRITY'):
        ReferenceBook(tmp_path).read(row['id'])
    manifest = json.loads((tmp_path / 'manifest.json').read_text())
    manifest['source_commit'] = 'tampered'
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(PlannerError, match='REFERENCE_INTEGRITY'):
        ReferenceBook(tmp_path)


def test_project_source_names_apply_only_to_links_in_the_book(tmp_path):
    from scripts.checks.documentation import check

    docs = tmp_path / 'docs'
    sources = docs / 'app/sources'
    originals = sources / 'project'
    originals.mkdir(parents=True)
    for name in ('README.md', 'app/README.md', 'app/PROGRESS.md'):
        (docs / name).write_text('# Руководство\n')
    index = sources / 'README.md'
    index.write_text('[Задание](project/20261118_конструктор.md)\n')
    before = check(tmp_path, book='app')
    note = originals / 'Личная заметка.md'
    note.write_text('[Черновик](не-опубликован.md)\n')
    assert check(tmp_path, book='app') == before
    for target in ('Личная%20заметка.md', 'unknown.md'):
        index.write_text(f'[Задание](project/{target})\n')
        with pytest.raises(ValueError, match='Имя исходного документа'):
            check(tmp_path, book='app')
    index.write_text('[Глава](../guide/missing.md)\n')
    with pytest.raises(ValueError, match='отсутствует'):
        check(tmp_path, book='app')


def test_multifile_project_bundles_python_and_checks_every_file(tmp_path, monkeypatch):
    from scripts.app import build_reference as builder

    root = tmp_path / 'sources'
    directory = root / 'tutorials/scenarios/S02'
    directory.mkdir(parents=True)
    for filename in ['README.md', 'LICENSE', 'tutorials/README.md']:
        (root / filename).write_text('Test\n')
    provider = root / 'external/learning/decision_transformer'
    provider.mkdir(parents=True)
    for filename in ['aps_decision_transformer.py', 'pyproject.toml', 'requirements-extra.lock']:
        (provider / filename).write_text('')
    files = {'main.py': b'raise RuntimeError("never run")\nPROJECT_CODE = project_program("x", inputs="world", worlds=True)\n', 'world.py': b'# world\n',
             'variants.py': b'config = {"a":1}'}
    for name, content in files.items():
        (directory / name).write_bytes(content)
    monkeypatch.setattr(builder, 'ROOT', root)
    monkeypatch.setattr(builder, 'DESTINATION', tmp_path / 'reference')
    builder.build()
    book = ReferenceBook(builder.DESTINATION)
    folder = 'tutorials/scenarios/S02/'
    assert set(files) <= {key.removeprefix(folder) for key in book.entries}
    record = book.read(folder + 'world.py')
    assert set(record['project_files']) == set(files)
    assert record['project_entry_file'] == 'main.py'
    assert record['project_digest'] == builder.project_digest(files)
    assert builder.project_digest(files | {'world.py': b'# changed'}) != record['project_digest']
    assert builder.project_digest(files | {'extra.py': b''}) != record['project_digest']
    assert book.project_files(record) == {name: raw.decode() for name, raw in files.items()}
    row = book.entries[folder + 'variants.py']
    (book.root / row['payload']).write_bytes(b'changed')
    with pytest.raises(PlannerError, match='REFERENCE_INTEGRITY'):
        damaged = ReferenceBook(builder.DESTINATION)
        damaged.project_files(damaged.read(folder + 'main.py'))


def test_project_archive_and_private_copy_are_complete_and_do_not_overwrite(clients):
    import io
    import zipfile
    _, users = clients
    owner = users['owner']
    created = owner.post('/api/v1/projects', json={'title': 'Reference copy'}).raise_for_status().json()
    base = '/api/v1/projects/' + created['project_id']
    owner.post(base + '/branches', json={'revision': created['revision'], 'branch_id': 'work'}).raise_for_status()
    root = base + '/workspaces'
    box = owner.post(root, json={'branch_id':'work', 'revision':created['revision'], 'graph_name':''}).raise_for_status().json()
    workspace = root + '/' + box['id']
    folder = Path('tutorials/scenarios/S02')
    identifier = (folder / 'world.py').as_posix()
    row = owner.get(base + '/reference/document', params={'id':identifier}).raise_for_status().json()
    params = {'id':identifier, 'snapshot':row['snapshot'], 'project':True}
    url = base + '/reference/download'
    assert users['stranger'].get(url, params=params).status_code == 404
    assert owner.get(url, params=params | {'snapshot':'old'}).status_code == 409
    download = owner.get(url, params=params).raise_for_status()
    assert download.headers['content-type'] == 'application/zip'
    assert download.headers['x-content-sha256'] == hashlib.sha256(download.content).hexdigest()
    files = {path.name: path.read_bytes() for path in folder.iterdir() if path.suffix == '.py'}
    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        assert {name:archive.read(name) for name in archive.namelist()} == {'S02/'+name: data for name,data in files.items()}

    def copy(key, version, directory='', user=owner):
        return user.post(workspace+'/tutorial', json={'identifier':identifier,'snapshot':row['snapshot'],
                         'directory':directory,'version':version}, headers={'Idempotency-Key':key})
    assert copy('other', 1, user=users['stranger']).status_code == 404
    saved = copy('first', 1).raise_for_status().json()
    assert saved['version'] == 2 and copy('first', 1).json() == saved
    assert set(owner.get(workspace).json()['files']) == set(files)
    for name, data in files.items():
        assert owner.get(workspace+'/file', params={'path':name}).json()['text'].encode() == data
    assert copy('stale', 1).status_code == 409
    assert copy('unsafe', 2, '..').status_code == 400
    owner.post(workspace+'/files', json={'version':2,'changes':{'copy/world.py':'# local'}},
               headers={'Idempotency-Key':'own'}).raise_for_status()
    assert copy('conflict', 3, 'copy').status_code != 200
    assert owner.get(workspace+'/file', params={'path':'copy/world.py'}).json()['text'] == '# local'
    assert 'copy/main.py' not in owner.get(workspace).json()['files']
    assert copy('alt', 3, 'example').raise_for_status().json()['version'] == 4
    assert all('example/'+path in owner.get(workspace).json()['files'] for path in files)
    validation = {'version':4, 'base_revision':created['revision'], 'bindings':{}}
    checked = owner.post(workspace+'/validate', json=validation)
    assert checked.status_code == 200, checked.text
    applied = owner.post(workspace+'/apply', json=validation | {'graph_name':''},
                         headers={'Idempotency-Key':'apply'})
    assert applied.status_code == 200, applied.text
    objects = owner.get(base+'/branches/work').json()['project']['items']
    assert {'spacecraft-demo','radiometer-world','spectral-line'} <= set(objects)
