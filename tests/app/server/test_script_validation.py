"""Bounded metadata/outputs, file monitoring and container-context refusals."""

import json
from types import SimpleNamespace

import pytest
from aps_app.jobs.queue.disk_usage import measure
from aps_app.jobs.offline.isolation import validate_container
from aps_app.scripts.collection import validate_result
from aps_app.scripts.spec import file_tree, output_schema, validate_json_output

from planner.domain import DataProduct
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore


@pytest.mark.parametrize('schema', [{'type': 'string', 'pattern': '(a+)+$'}, {'$ref': 'https://example.invalid/schema'},
                                  {'anyOf': [{'type': 'number'}]}, {'enum': list(range(33))}])
def test_unsupported_schemas_are_explicitly_rejected(schema):
    with pytest.raises(PlannerError, match='SCRIPT_SCHEMA_INVALID'):
        output_schema(schema)


def test_json_metadata_node_count_is_bounded():
    with pytest.raises(PlannerError, match='SCRIPT_OUTPUT_LIMIT'):
        validate_json_output(list(range(10001)), True)


def test_file_directory_collision_is_rejected_before_staging():
    with pytest.raises(PlannerError, match='SCRIPT_PATH_CONFLICT'):
        file_tree(['results', 'results/answer.json'])


def test_monitor_never_follows_symlink_and_reports_real_logical_bytes(tmp_path):
    root = tmp_path / 'work'
    root.mkdir()
    outside = tmp_path / 'outside'
    outside.write_bytes(b'x' * 1000)
    (root / 'link').symlink_to(outside)
    (root / 'data').write_bytes(b'1234567')
    result = measure([root], limit=10)
    assert result['logical_bytes'] == 7 and not result['over_limit']
    (root / 'data').write_bytes(b'x' * 11)
    assert measure([root], limit=10)['over_limit']


def test_host_directory_is_not_container_attestation(tmp_path):
    (tmp_path / '.aps-launch-gate.json').write_text(json.dumps({'format_id': 'aps-launch-gate-1.0', 'identity': 'test'}))
    with pytest.raises(PlannerError, match='SCRIPT_ISOLATION_REQUIRED'):
        validate_container(tmp_path, 'test')


def test_collector_validator_checks_actual_output_bytes_again(tmp_path):
    store = ProjectStore(tmp_path / 'data')
    project = store.create('validation')
    code = store.put_artifact(project.name, b'{}', role='script-code-manifest')
    log = store.put_artifact(project.name, b'', role='script-log', media_type='text/plain')
    invalid = store.put_artifact(project.name, b'"not an integer"', role='script-output', media_type='application/json')
    spec = DataProduct(name='program', format_id='aps-script-1.0', data={
        'code_ref': code.to_dict(), 'entrypoint': 'main.py', 'argv': [], 'environment': {}, 'inputs': {},
        'outputs': {'answer': {'path': 'answer.json', 'media_type': 'application/json', 'max_bytes': 1024, 'json_schema': {'type': 'integer'}}},
        'seed': 0, 'network': 'none', 'disk_bytes': 1024**2, 'log_bytes': 1024})
    result = DataProduct(name='result', format_id='aps-script-result-1.0',
        artifacts={'answer': invalid, 'log/stdout': log, 'log/stderr': log},
        data={'exit_code': 0, 'code_ref': code.to_dict(), 'entrypoint': 'main.py', 'seed': 0, 'outputs': ['answer'], 'network': 'none'})
    context = SimpleNamespace(project=project, artifact_store=store, materialize=lambda value: value)
    with pytest.raises(PlannerError, match='SCRIPT_OUTPUT_SCHEMA'):
        validate_result(result, spec, {}, context)
