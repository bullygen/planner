"""Packaged source bytes and HTTP scope, with no tutorial import or execution."""

import hashlib
from pathlib import Path

import pytest
from aps_app.adapters.reference.book import ReferenceBook

from planner.errors import PlannerError

from .test_project_http import clients as clients  # noqa: PLC0414


def test_reference_bundle_preserves_all_tutorials_and_current_library_pages():
    book = ReferenceBook()
    expected = {path.as_posix() for path in Path('tutorials').rglob('*.py')}
    actual = {row['id'] for row in book.index(book='tutorials', limit=200)['entries'] if row['kind'] == 'tutorial'}
    assert actual == expected and len(actual) >= 66
    assert 'tutorials/antenna/19_instruments.py' in actual
    for identifier in actual:
        value = book.read(identifier)
        original = Path(identifier).read_bytes()
        assert value['content'].encode() == original
        assert value['sha256'] == hashlib.sha256(original).hexdigest()
        assert value['execution_status'] == 'NOT_EXECUTED'
    for chapter in ('API', 'ERRORS'):
        manual = book.read(f'docs/planner/architecture/{chapter}.md')
        assert manual['content'].encode() == Path(manual['id']).read_bytes()
    assert book.read('docs/planner/TUTORIALS.md')['links']['../../tutorials/antenna/01_hierarchy.py']['id'] == 'tutorials/antenna/01_hierarchy.py'
    assert not any(key.startswith(('docs/agents/', '.codex/agents/'))
                   or '/sources/project/' in key or key.endswith('PROGRESS.md') for key in book.entries)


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
                       'docs/agents/SESSION.md', '.codex/agents/aps_research.toml'):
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
