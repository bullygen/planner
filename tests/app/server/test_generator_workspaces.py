"""Multiple real Python preparations compose through the existing revision/queue APIs."""

import json
from copy import deepcopy

import pytest

from aps_app.adapters.web.api import check_server_input_paths
from planner.errors import PlannerError
from .test_generators import source
from .test_prepared_inputs import preparation, preview, adopt, output_program

__all__ = ['preparation']
BINDING = "{'world': entities[0]['name']}"


def prepare_pair(preparation):
    service, project, _, produce = preparation
    description, files = source()
    files = {path: output_program(text, BINDING) if path != 'main.py' else text for path, text in files.items()}
    files['aps-project.json'] = json.dumps(description)
    for name in ('left', 'right'):
        path = name + '.py'
        prefix = files[path].rsplit("\nPath(ctx['outputs']['project']).write_text", 1)[0]
        ws, job = produce(program=prefix, entrypoint=path, extra_files={key: value for key, value in files.items() if key != path}, binding_expression=BINDING)
        accepted = adopt(service, project, ws, preview(service, project, ws, job, 'preview-' + name), 'adopt-' + name)
        assert accepted['status'] == 'accepted', accepted
    return service, project, service.read(project, 'owner', ws['id']), produce


def validate(service, project, ws):
    return service.validate(project, 'owner', ws['id'], version=ws['version'], base_revision=ws['base_revision'],
        bindings={}, source_guard=check_server_input_paths)


def test_two_generators_keep_independent_parameters_and_rerun_only_the_changed_one(preparation, monkeypatch):
    from aps_app.jobs.worker import run_worker
    service, project, ws, produce = prepare_pair(preparation)
    assert validate(service, project, ws)['status'] == 'valid'
    original_right = service.projects.read_preparation(project, 'work', 'owner', object_name='right')
    state = service.parameter_state(project, 'owner', ws['id'], base_revision=ws['base_revision'], object_name='left')
    assert set(state['parameters']) == {'left-name', 'left-width'}
    saved = service.patch_parameters(project, 'owner', ws['id'], version=ws['version'], base_revision=ws['base_revision'],
        object_name='left', values={'left-name': 'left-v2', 'left-width': 3.5}, request_key='change-left')
    assert saved['status'] == 'saved' and set(saved['parameters']) == {'left-name', 'left-width'}, saved
    ws = service.read(project, 'owner', ws['id'])
    with pytest.raises(PlannerError, match='SOURCE_PARAMETER_PREPARATION_REQUIRED'):
        validate(service, project, ws)
    from aps_app.projects.code.project_source import source_paths
    declaration = json.loads(service.read_file(project, 'owner', ws['id'], 'aps-project.json')['text'])
    files = {path: service.read_file(project, 'owner', ws['id'], path)['text'] for path in ['aps-project.json', *source_paths(declaration)]}
    prefix = files.pop('left.py').rsplit("\nPath(ctx['outputs']['project']).write_text", 1)[0]
    ws, job = produce(program=prefix, entrypoint='left.py', extra_files=files, binding_expression=BINDING)
    accepted = adopt(service, project, ws, preview(service, project, ws, job, 'second-left'), 'adopt-second-left')
    assert accepted['status'] == 'accepted', accepted
    assert service.projects.read_preparation(project, 'work', 'owner', object_name='right')['job_id'] == original_right['job_id']
    ws = service.read(project, 'owner', ws['id'])
    assert validate(service, project, ws)['status'] == 'valid'
    main = service.read_file(project, 'owner', ws['id'], 'main.py')['text']
    saved = service.save(project, 'owner', ws['id'], version=ws['version'], changes={
        'main.py': main + '\ndef unrelated_analysis():\n    raise RuntimeError("must not run")\n'}, request_key='analysis')
    ws = service.read(project, 'owner', ws['id'])
    applied = service.apply(project, 'owner', ws['id'], version=ws['version'], base_revision=ws['base_revision'],
        graph_name='owned-inputs', bindings={}, request_key='apply-owned', source_guard=check_server_input_paths)
    assert applied['status'] == 'accepted', applied
    source_doc = service.projects.read_source(project, 'work', 'owner', object_name='owned-inputs')
    assert source_doc['manifest']['sections']['program']['inputs']['left']['prepared']['generator'] == 'left'
    from planner.runtime import extensions
    from aps_app.jobs.job_manager import JobManager
    from aps_app.jobs.queue.store import SQLQueueStore
    monkeypatch.setattr(extensions, 'installed_plugins', produce.installed_plugins)
    service.projects.jobs = JobManager(service.projects.store, queue_store=SQLQueueStore(service.database))
    monkeypatch.setenv('APS_DATABASE_URL', service.database.engine.url.render_as_string(hide_password=False))
    service.projects.jobs.queue.resources.configure_pool('local', capacity={'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'max_jobs': 1})
    queued = service.submit(project, 'owner', ws['id'], version=applied['workspace_version'], bindings={},
        budget={'cpu_count': 1, 'rss_bytes': 256 * 1024**2, 'wall_time_s': 20., 'cpu_time_s': 20.}, environment=None, request_key='run-owned')
    run_worker(service.projects.store.root, once=True, job_id=queued['job_id'], pool_id='local')
    terminal = service.projects.jobs.get(queued['job_id'])
    assert terminal['status'] == 'COMPLETE', {'status': terminal['status'], 'error': terminal['error']}
    result = service.job(project, 'owner', ws['id'], queued['job_id'], result=True)
    steps = result['result']['data']['steps']
    assert steps['left_data']['output']['value'] == {'width_m': 3.5}
    assert steps['right_data']['output']['value'] == {'width_m': 2.5}
    items = service.projects.read(project, 'work', 'owner')['project']['items']
    assert items['left']['data']['width_m'] == 1.5 and items['left-v2']['data']['width_m'] == 3.5
    import os
    if destination := os.environ.get('APS_GENERATOR_EVIDENCE'):
        from pathlib import Path
        target = Path(destination).resolve()
        assert target.is_relative_to(Path(__file__).resolve().parents[3] / 'build/verification')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({'status': 'PASS', 'result': result, 'source': source_doc,
            'origins': {name: service.projects.read_preparation(project, 'work', 'owner', object_name=name)
                        for name in ('left', 'left-v2', 'right')},
            'objects': {name: items[name] for name in ('left', 'left-v2', 'right')},
            'container_transport': 'MOCKED_PROTOCOL_FIXTURE', 'graph_worker': 'actual_process',
            'scientific_acceptance': False}, indent=2) + '\n')


def test_input_cannot_claim_another_generator_or_another_output(preparation):
    service, project, ws, _ = prepare_pair(preparation)
    original = json.loads(service.read_file(project, 'owner', ws['id'], 'aps-project.json')['text'])
    for index, (owner, expected) in enumerate([
        ({'generator': 'right', 'binding': 'world'}, '1268_SOURCE_GENERATOR_MISMATCH'),
        ({'generator': 'left', 'binding': 'missing'}, '1268_SOURCE_GENERATOR_MISMATCH'),
    ]):
        description = deepcopy(original)
        description['sections']['program']['inputs']['left']['prepared'] = owner
        saved = service.save(project, 'owner', ws['id'], version=ws['version'],
            changes={'aps-project.json': json.dumps(description)}, request_key='wrong-' + str(index))
        assert service.draft(project, 'owner', ws['id'], saved['request_id'])['payload']['kind'] == 'save'
        with pytest.raises(PlannerError, match='DRAFT_NOT_FOUND'):
            service.preparation_document(project, 'owner', ws['id'], saved['request_id'])
        ws = service.read(project, 'owner', ws['id'])
        with pytest.raises(PlannerError, match=expected): validate(service, project, ws)


def test_free_code_change_only_blocks_the_owned_input(preparation):
    service, project, ws, _ = prepare_pair(preparation)
    text = service.read_file(project, 'owner', ws['id'], 'left.py')['text']
    service.save(project, 'owner', ws['id'], version=ws['version'], changes={
        'left.py': text.replace("'width_m': width", "'width_m': width, 'shape': width * 2")}, request_key='shape')
    ws = service.read(project, 'owner', ws['id'])
    with pytest.raises(PlannerError, match='SOURCE_PREPARATION_STALE'): validate(service, project, ws)
    description = json.loads(service.read_file(project, 'owner', ws['id'], 'aps-project.json')['text'])
    description['sections']['program']['inputs']['left'].pop('prepared')
    # Explicitly consume an immutable published input; do not claim ownership of its builder.
    service.save(project, 'owner', ws['id'], version=ws['version'], changes={'aps-project.json': json.dumps(description)}, request_key='published-input')
    ws = service.read(project, 'owner', ws['id'])
    assert validate(service, project, ws)['status'] == 'valid'
