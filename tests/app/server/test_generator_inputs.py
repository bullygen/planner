"""Declared data/launch inputs remain source-owned without being executed by parsing."""

from copy import deepcopy
import pytest

from aps_app.projects.code.preparation.generator_inputs import validate, verify
from aps_app.projects.code.preparation.generators import signature
from aps_app.projects.code.project_source import manifest, parse, patch_parsed
from aps_app.jobs.execution.receipt import require_environment, require_executor
from aps_app.scripts.bundle import declaration
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore
from .test_generators import source


def execution():
    return {'argv': ['--mode', 'user'], 'environment': {'APS_USER_MODE': 'custom'}, 'inputs': {}, 'seed': 7, 'runtime_digest': 'a' * 64}


def test_text_data_is_preserved_as_data_and_only_invalidates_its_declared_generators():
    description, files = source()
    description['generators']['left']['data_files'] = ['catalogue.csv']
    files['catalogue.csv'] = 'ID,coordinate\nsource-1,1.25\nnot Python at all !\n'
    parsed = parse(description, files)
    assert parsed.files['catalogue.csv'] == files['catalogue.csv'] and 'catalogue.csv' not in parsed.modules
    entity = deepcopy(parsed.entity); entity['steps']['left_data']['attributes']['get'] = 'name'
    assert patch_parsed(parsed, entity).files['catalogue.csv'] == files['catalogue.csv']
    changed = {**files, 'catalogue.csv': 'ID,coordinate\nsource-1,2.5\n'}
    assert signature(description, changed, 'left') != signature(description, files, 'left')
    assert signature(description, changed, 'right') == signature(description, files, 'right')


@pytest.mark.parametrize('files', ['x.csv', ['../x.csv'], ['x.py'], ['/catalogue.json'], ['x.csv', 'x.csv'], [None]])
def test_data_paths_do_not_hide_code_or_escape_the_workspace(files):
    description, _ = source(); description['generators']['left']['data_files'] = files
    with pytest.raises(PlannerError, match='1266_SOURCE_GENERATOR_INVALID|1656_WORKSPACE_PATH_INVALID'): manifest(description)


@pytest.mark.parametrize('change', [
    {'seed': True}, {'seed': -1}, {'environment': {'PYTHONPATH': '/private'}},
    {'inputs': {'catalog': {'sha256': 'a' * 64}}}, {'runtime_digest': 'latest'}, {'argv': 'python arbitrary.py'},
])
def test_execution_uses_the_existing_script_input_contract(change):
    code = '1185_SCRIPT_POLICY_INVALID|1174_SCRIPT_ENVIRONMENT_INVALID|1177_SCRIPT_INPUT_INVALID|1263_SOURCE_GENERATOR_EXECUTION_INVALID|1169_SCRIPT_ARGUMENTS_INVALID'
    with pytest.raises(PlannerError, match=code): validate(execution() | change)


def test_script_parameters_must_match_the_declaration_before_dispatch(tmp_path):
    store = ProjectStore(tmp_path); project = store.create('test')
    description, files = source(); description['generators']['left']['execution'] = execution()
    files['main.py'] = f'PROJECT_CODE = {description!r}\n' + files['main.py']
    entity = declaration(store, project.name, name='prepare', files=files, entrypoint='left.py',
        inputs={}, outputs={'answer': {'path': 'answer.json', 'media_type': 'application/json', 'max_bytes': 1024, 'json_schema': True}},
        seed=7, disk_bytes=1024**2, log_bytes=1024, argv=execution()['argv'], environment=execution()['environment'])
    assert verify(store, project.name, entity.data) == execution()
    for key, value in [('seed', 8), ('argv', []), ('environment', {})]:
        with pytest.raises(PlannerError, match='SOURCE_GENERATOR_EXECUTION_MISMATCH'):
            verify(store, project.name, entity.data | {key: value})


def test_runtime_requirement_is_checked_at_admission_and_against_the_worker_envelope():
    require_executor({'provenance': {'environment': None}}, 'process')
    required = {'environment_digest': 'a' * 64, 'executor': 'podman'}
    require_environment(required, 'a' * 64)
    request = {'execution_requirements': required, 'provenance': {'environment': {'manifest_digest': 'a' * 64}}}
    require_executor(request, 'podman')
    for actual in (None, 'b' * 64):
        with pytest.raises(PlannerError, match='EXECUTION_ENVIRONMENT_MISMATCH'):
            require_environment(required, actual)
        with pytest.raises(PlannerError, match='EXECUTION_ENVIRONMENT_MISMATCH'):
            require_executor({**request, 'provenance': {'environment': {'manifest_digest': actual}}}, 'podman')
