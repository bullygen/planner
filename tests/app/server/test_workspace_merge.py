"""Graph-origin edits merge with private code, using immutable three-way bases."""

from copy import deepcopy

import pytest

from aps_app.adapters.web.api import check_server_input_paths
from aps_app.projects.code import embedded
from planner.errors import PlannerError
from .test_project_source_workspace import sources, apply
from .test_workspaces import workspace

__all__ = ['workspace']


def prepared(workspace):
    service, project, ws = workspace
    files = sources()
    service.save(project, 'owner', ws['id'], version=1, changes=files, request_key='seed')
    accepted = apply(service, project, ws)
    assert accepted['status'] == 'accepted', accepted
    ws = service.read(project, 'owner', ws['id'])
    return service, project, ws, files


def graph_edit(service, project, revision, *, get='type'):
    source = service.projects.read_source(project, 'work', 'owner', object_name='graph', revision=revision)
    entity = deepcopy(source['entity'])
    entity['steps']['label']['attributes']['get'] = get
    changed = service.projects.configure(project, 'work', 'owner', base_revision=revision, entity=entity, source_origin='graph')
    assert changed['status'] == 'accepted', changed
    return changed


def preview(service, project, ws, changed, *, key='preview', graph='graph'):
    return service.merge_preview(project, 'owner', ws['id'], version=ws['version'], target_revision=changed['revision'],
        target_graph=graph, request_key=key)


def merge(service, project, ws, draft, resolutions=None, *, key='merge'):
    return service.merge_apply(project, 'owner', ws['id'], draft['request_id'], version=ws['version'],
        resolutions=resolutions or {}, request_key=key)


def test_graph_change_preserves_local_builder_comments_and_unpublished_files(workspace):
    service, project, ws, files = prepared(workspace)
    original_revision = ws['base_revision']
    local = files['main.py'].replace('expensive_builder_that_must_not_run()', 'my_changed_builder()  # local choice')
    saved = service.save(project, 'owner', ws['id'], version=ws['version'], changes={'main.py': local, 'personal.py': '# private'}, request_key='local')
    ws = service.read(project, 'owner', ws['id'])
    changed = graph_edit(service, project, ws['base_revision'])
    draft = preview(service, project, ws, changed)
    assert draft['status'] == 'ready'
    assert preview(service, project, ws, changed) == draft
    assert service.read(project, 'owner', ws['id'])['head_commit'] == saved['code_commit']
    compared = service.merge_file(project, 'owner', ws['id'], draft['request_id'], 'main.py')
    assert compared['base'] == files['main.py'] and compared['local'] == local
    assert 'my_changed_builder()  # local choice' in compared['merged'] and "get='type'" in compared['merged']
    result = merge(service, project, ws, draft)
    assert result['status'] == 'merged' and result['requires_apply'] is True, result
    assert merge(service, project, ws, draft) == result
    assert service.read_file(project, 'owner', ws['id'], 'personal.py')['text'] == '# private'
    assert service.projects.read(project, 'work', 'owner')['revision'] == changed['revision']
    with pytest.raises(PlannerError, match='WORKSPACE_UNAPPLIED'):
        service.submit(project, 'owner', ws['id'], version=result['version'], bindings={}, budget=None, environment=None, request_key='not-yet')
    ws = service.read(project, 'owner', ws['id'])
    published = apply(service, project, ws, version=ws['version'], key='publish-merged')
    assert published['status'] == 'accepted', published
    code = service.projects.read_source(project, 'work', 'owner', object_name='graph')
    assert 'my_changed_builder' in code['source_text'] and "get='type'" in code['source_text']
    history = service.projects.read_source(project, 'work', 'owner', object_name='graph', revision=original_revision)
    assert history['source_text'] == files['main.py']


def test_conflict_never_replaces_local_text_and_explicit_resolution_keeps_original_receipt(workspace):
    service, project, ws, files = prepared(workspace)
    local = files['main.py'].replace("label = planner.inspect(item, get='name')", "label = planner.inspect(item, get='data')")
    service.save(project, 'owner', ws['id'], version=ws['version'], changes={'main.py': local}, request_key='local')
    ws = service.read(project, 'owner', ws['id']); changed = graph_edit(service, project, ws['base_revision'])
    draft = preview(service, project, ws, changed)
    assert draft['status'] == 'conflicted' and draft['files']['main.py']['conflict']
    compared = service.merge_file(project, 'owner', ws['id'], draft['request_id'], 'main.py')
    assert '<<<<<<< workspace' in compared['merged'] and '||||||| accepted-base' in compared['merged']
    assert service.read_file(project, 'owner', ws['id'], 'main.py')['text'] == local
    failed = merge(service, project, ws, draft)
    assert failed['status'] == 'invalid' and failed['code'] == '1283_SOURCE_MERGE_UNRESOLVED'
    chosen = compared['incoming'] + '\n# Explicit resolution preserves my note.\n'
    result = merge(service, project, ws, draft, {'main.py': chosen}, key='resolved')
    assert result['status'] == 'merged' and result['requires_apply']
    assert service.read_file(project, 'owner', ws['id'], 'main.py')['text'] == chosen
    assert service.merge_file(project, 'owner', ws['id'], draft['request_id'], 'main.py')['local'] == local


@pytest.mark.parametrize('race', ['files', 'branch'])
def test_preview_is_fenced_against_concurrent_code_or_branch_changes(workspace, race):
    service, project, ws, files = prepared(workspace)
    changed = graph_edit(service, project, ws['base_revision']); draft = preview(service, project, ws, changed)
    if race == 'files':
        service.save(project, 'owner', ws['id'], version=ws['version'], changes={'note.py': '# later'}, request_key='race')
    else:
        graph_edit(service, project, changed['revision'], get='isactive')
    result = merge(service, project, ws, draft)
    assert result['status'] == 'conflict'
    assert result['code'] == ('1645_WORKSPACE_CONFLICT' if race == 'files' else '1061_REVISION_CONFLICT')
    assert service.read_file(project, 'owner', ws['id'], 'main.py')['text'] == files['main.py']


def test_lineage_and_private_access_are_checked_before_returning_comparison(workspace, monkeypatch):
    service, project, ws, _ = prepared(workspace)
    first = graph_edit(service, project, ws['base_revision'])
    second = graph_edit(service, project, first['revision'], get='isactive')
    draft = preview(service, project, ws, second)
    assert draft['status'] == 'ready'
    service.projects.set_member(project, 'owner', 'other', role='editor')
    with pytest.raises(PlannerError, match='WORKSPACE_NOT_FOUND'):
        service.merge_file(project, 'other', ws['id'], draft['request_id'], 'main.py')
    with pytest.raises(PlannerError, match='WORKSPACE_FILE_NOT_FOUND'):
        service.merge_file(project, 'owner', ws['id'], draft['request_id'], 'personal.py')
    source = service.projects.read_source(project, 'work', 'owner', object_name='graph')
    unrelated = deepcopy(source['entity']); unrelated['name'] = 'unrelated'
    # Older revisions can contain an independent declaration without a source parent.
    with monkeypatch.context() as legacy:
        legacy.setattr(service.projects, '_active_workflow', lambda *_: None)
        changed = service.projects.configure(project, 'work', 'owner', base_revision=second['revision'], entity=unrelated)
    assert changed['status'] == 'accepted'
    with pytest.raises(PlannerError, match='SOURCE_MERGE_UNRELATED'):
        preview(service, project, ws, changed, key='unrelated', graph='unrelated')


def test_clean_merge_can_use_the_already_accepted_graph_without_republishing(workspace):
    service, project, ws, _ = prepared(workspace)
    changed = graph_edit(service, project, ws['base_revision'])
    draft = preview(service, project, ws, changed)
    result = merge(service, project, ws, draft)
    assert result['status'] == 'merged' and result['requires_apply'] is False, result
    assert service.read(project, 'owner', ws['id'])['applied_revision'] == changed['revision']
    validated = service.validate(project, 'owner', ws['id'], version=result['version'], base_revision=changed['revision'],
        bindings={}, source_guard=check_server_input_paths)
    assert validated['entity']['name'] == 'graph'


def test_failed_merge_publication_rolls_back_visible_git_head_and_can_be_retried(workspace, monkeypatch):
    service, project, ws, _ = prepared(workspace)
    changed = graph_edit(service, project, ws['base_revision']); draft = preview(service, project, ws, changed)
    original = service._finish
    def crash(connection, record, response):
        result = original(connection, record, response)
        if response['status'] == 'merged': raise OSError('merge receipt failure')
        return result
    monkeypatch.setattr(service, '_finish', crash)
    with pytest.raises(OSError, match='merge receipt failure'):
        merge(service, project, ws, draft)
    assert service.read(project, 'owner', ws['id'])['head_commit'] == ws['head_commit']
    monkeypatch.setattr(service, '_finish', original)
    assert merge(service, project, ws, draft)['status'] == 'merged'


def test_invalid_resolution_remains_a_private_draft_and_never_replaces_accepted_graph(workspace):
    service, project, ws, files = prepared(workspace)
    local = files['main.py'].replace("label = planner.inspect(item, get='name')", "label = planner.inspect(item, get='data')")
    service.save(project, 'owner', ws['id'], version=ws['version'], changes={'main.py': local}, request_key='local')
    ws = service.read(project, 'owner', ws['id']); changed = graph_edit(service, project, ws['base_revision'])
    draft = preview(service, project, ws, changed)
    incomplete = local.replace('label = planner.inspect(', 'label = unfinished((')
    result = merge(service, project, ws, draft, {'main.py': incomplete})
    assert result['status'] == 'merged' and result['validation_code'] == '1299_SOURCE_SYNTAX'
    assert service.read_file(project, 'owner', ws['id'], 'main.py')['text'] == incomplete
    assert service.projects.read(project, 'work', 'owner')['revision'] == changed['revision']
    with pytest.raises(PlannerError, match='WORKSPACE_UNAPPLIED'):
        service.submit(project, 'owner', ws['id'], version=result['version'], bindings={}, budget=None, environment=None, request_key='invalid')


def test_changed_local_projection_owner_is_not_silently_merged_into_an_unused_function(workspace):
    service, project, ws, files = prepared(workspace)
    declaration = embedded.declaration(files['main.py'])[3]
    declaration['sections']['program']['symbol'] = 'main.py:build_world'
    service.save(project, 'owner', ws['id'], version=ws['version'], changes={'main.py': embedded.replace(files['main.py'], declaration)}, request_key='scope')
    ws = service.read(project, 'owner', ws['id']); changed = graph_edit(service, project, ws['base_revision'])
    with pytest.raises(PlannerError, match='SOURCE_MERGE_SCOPE'):
        preview(service, project, ws, changed)


def test_v1_graph_scoped_reader_does_not_receive_parent_configuration_metadata(workspace):
    service, project, ws = workspace
    original = service.projects.read_source(project, 'work', 'owner', object_name='graph')
    entity = deepcopy(original['entity']); entity['steps']['read']['get'] = 'name'
    saved = service.projects.configure(project, 'work', 'owner', base_revision=ws['base_revision'], entity=entity, source_origin='graph')
    assert saved['status'] == 'accepted'
    service.projects.set_member(project, 'owner', 'reader', role='reader', read_paths=['/items/graph'], write_paths=[])
    result = service.projects.read_source(project, 'work', 'reader', object_name='graph')
    assert result['entity']['name'] == 'graph' and 'source_parent' not in result
