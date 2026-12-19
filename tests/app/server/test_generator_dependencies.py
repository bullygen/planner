"""Pinned data, argv, variables and runtime survive real bounded preparation jobs."""

import json
from copy import deepcopy

import pytest

from aps_app.adapters.web.api import check_server_input_paths
from aps_app.projects.catalogue.manifest import export_environment
from aps_app.projects.catalogue.store import EnvironmentStore
from planner import MissionPlanner
from planner.domain import DataProduct
from planner.errors import PlannerError
from .test_prepared_inputs import preparation, preview, adopt, project_source

__all__ = ['preparation']


def program(description):
    entity = description['sections']['program']['inputs']['world']['entity']
    return project_source(description, f'''
def main():
    pass

def run_experiment(planner, project):
    world = project.get_item({entity!r})
    # aps:region read v2
    # aps:node inspect_world
    result = planner.inspect(world, get='data')
    # aps:end read
    return result
''')


def setup(preparation):
    service, project, ws, produce = preparation
    reference = service.projects.store.put_artifact(project, b'{"offset": 5}', role='user-calibration', media_type='application/json')
    published = service.projects.configure(project, 'work', 'owner', base_revision=ws['base_revision'],
        entity=DataProduct(name='calibration', format_id='user-data', artifacts={'data': reference}).to_dict())
    assert published['status'] == 'accepted'
    environment = EnvironmentStore(service.database).select('scripts', 1)[1]
    execution = {'argv': ['4'], 'environment': {'APS_USER_GAIN': '3'}, 'inputs': {'calibration': reference.to_dict()}, 'seed': 7,
        'runtime_digest': environment['digest']}
    description = {'format_id': 'aps-project-code-2.0', 'entrypoint': 'main.py:main',
        'sections': {'program': {'symbol': 'main.py:run_experiment', 'projection': 'regions',
            'planner_parameter': 'planner', 'project_parameter': 'project',
            'inputs': {'world': {'entity': 'world', 'prepared': {'generator': 'world', 'binding': 'world'}}}}},
        'generators': {'world': {'entrypoint': 'prepare.py', 'files': ['prepare.py'], 'data_files': ['catalogue.json'],
            'parameters': [], 'execution': execution}}}
    code = '''import json, os, sys
from pathlib import Path
from planner.domain import DataProduct

ctx = json.loads(Path(os.environ['APS_SCRIPT_CONTEXT']).read_text())
catalogue = json.loads((Path(ctx['code_directory']) / 'catalogue.json').read_text())
calibration = json.loads(Path(ctx['inputs']['calibration']).read_text())
value = catalogue['value'] * float(os.environ['APS_USER_GAIN']) + float(sys.argv[1]) + calibration['offset']
entities = [DataProduct(name='world', format_id='dependency-world', data={'value': value, 'seed': ctx['seed']}).to_dict()]
'''
    def run(description, code, data, *, revision=None):
        return produce(program=code, extra_files={'main.py': program(description), 'catalogue.json': json.dumps(data)},
            binding_expression="{'world': entities[0]['name']}", base_revision=revision,
            script_inputs={key: description['generators']['world']['execution'][key] for key in ('argv', 'environment', 'inputs', 'seed')})
    ws, job = run(description, code, {'value': 2}, revision=published['revision'])
    result = adopt(service, project, ws, preview(service, project, ws, job))
    assert result['status'] == 'accepted', result
    return service, project, service.read(project, 'owner', ws['id']), description, code, run, job


def validate(service, project, ws):
    return service.validate(project, 'owner', ws['id'], version=ws['version'], base_revision=ws['base_revision'],
        bindings={}, source_guard=check_server_input_paths)


def test_data_change_requires_preparation_and_new_snapshot_keeps_the_old_world(preparation):
    service, project, ws, description, code, run, first_job = setup(preparation)
    assert validate(service, project, ws)['status'] == 'valid'
    origin = service.projects.read_preparation(project, 'work', 'owner', object_name='world')
    assert origin['execution'] == description['generators']['world']['execution']
    assert origin['execution_binding'] == 'declared' and origin['runtime']['id'] == 'scripts'
    service.save(project, 'owner', ws['id'], version=ws['version'], changes={'catalogue.json': '{"value": 4}'}, request_key='data-change')
    ws = service.read(project, 'owner', ws['id'])
    with pytest.raises(PlannerError, match='SOURCE_PREPARATION_STALE'): validate(service, project, ws)
    description['sections']['program']['inputs']['world']['entity'] = 'world-v2'
    ws, job = run(description, code.replace("'world'", "'world-v2'"), {'value': 4})
    result = adopt(service, project, ws, preview(service, project, ws, job, 'new-preview'), 'new-adopt')
    assert result['status'] == 'accepted', result
    ws = service.read(project, 'owner', ws['id'])
    assert validate(service, project, ws)['status'] == 'valid'
    current = service.projects.read(project, 'work', 'owner')['project']['items']
    assert current['world']['data'] == {'value': 15., 'seed': 7}
    assert current['world-v2']['data'] == {'value': 21., 'seed': 7}
    assert service.projects.read_preparation(project, 'work', 'owner', object_name='world')['job_id'] == first_job


def test_changes_to_arguments_data_references_seed_and_runtime_invalidate_the_binding(preparation):
    service, project, ws, description, _, _, _ = setup(preparation)
    for index, change in enumerate([{'argv': ['5']}, {'environment': {'APS_USER_GAIN': '5'}}, {'inputs': {}},
                                  {'seed': 8}, {'runtime_digest': 'b' * 64}]):
        changed = deepcopy(description); changed['generators']['world']['execution'].update(change)
        service.save(project, 'owner', ws['id'], version=ws['version'], changes={'main.py': program(changed)}, request_key=f'change-{index}')
        ws = service.read(project, 'owner', ws['id'])
        with pytest.raises(PlannerError, match='SOURCE_GENERATOR_EXECUTION_STALE'): validate(service, project, ws)


def test_direct_submission_cannot_choose_another_runtime_for_the_same_recipe(preparation):
    service, project, _, _, _, _, job_id = setup(preparation)
    jobs = service.projects.jobs; job = jobs.get(job_id)
    envelope = jobs.read_request(job)
    assert envelope['execution_requirements']['environment_digest'] == envelope['provenance']['environment']['manifest_digest']
    with MissionPlanner(service.projects.store.open(project), plugins=service.projects.plugins) as planner:
        other = export_environment(planner=planner, image_ref='example.invalid/aps@sha256:' + 'b' * 64)
    EnvironmentStore(service.database).publish('other', other)
    with pytest.raises(PlannerError, match='EXECUTION_ENVIRONMENT_MISMATCH'):
        service.projects.submit(project, 'work', 'owner', revision=envelope['provenance']['experiment_revision']['revision'],
            operation='run_script', object_name=job['object_name'], attributes={}, request_key='wrong-runtime',
            environment={'id': 'other', 'revision': 1})
    assert len(jobs.list(project)) == 1
