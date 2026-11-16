"""Входные файлы объявляет прибор; HTTP не знает SOAP и не запускает моделей."""

import ast
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mission_planner.adapters.web import api
from mission_planner.app.extensions import ApplicationPlugin, validate_plugins
from mission_planner.domain import DataProduct
from mission_planner.errors import PlannerError
from mission_planner.ports.tasks import ScenarioTask


class InspectImported(ScenarioTask):
    TASK = 'inspect_imported_fixture'
    READ_ONLY = True
    RESULT_TYPES = (dict,)
    INPUT_FORMATS = {'dataproduct': ('laboratory-1.0',)}

    def run_dataproduct(self, obj, attributes):
        return obj.data


INSPECTION = ApplicationPlugin(name='fixture-inspection', tasks=(InspectImported,))


LAB = ApplicationPlugin(name='laboratory', configuration_files=('detector-response.dat',),
                        configuration_file_keys=('response_table',))


@pytest.mark.parametrize('field', ['configuration_files', 'configuration_file_keys'])
@pytest.mark.parametrize('values', [('a', 'a'), ('../a',), ('/a',), ('a\\b',), ('.',), ('',), (None,), ['a']])
def test_invalid_plugin_file_declarations_are_rejected(field, values):
    with pytest.raises(PlannerError, match='PLUGIN_INPUT_FILES_INVALID'):
        validate_plugins((ApplicationPlugin(name='bad', **{field: values}),))


def test_server_has_no_soap_file_vocabulary_and_builtin_declares_existing_inputs():
    from mission_planner.plugins.builtin import application_plugin
    from soap_adapter.payload import DEFAULT_INPUT_FILES
    plugin = application_plugin()
    validate_plugins((plugin, LAB))
    assert set(DEFAULT_INPUT_FILES.values()) <= set(plugin.configuration_files)
    assert 'ТЭ6_polygons.vtk' in plugin.configuration_files
    assert plugin.configuration_file_keys == ('vtk_coeffs',)
    literals = {node.value for node in ast.walk(ast.parse(Path(api.__file__).read_text()))
                if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    assert not literals.intersection((*plugin.configuration_files, *plugin.configuration_file_keys))
    api.check_server_input_paths({'shape': {'vtk_coeffs': 'ТЭ6_polygons.vtk'}},
        allowed_files=plugin.configuration_files, file_keys=plugin.configuration_file_keys)


@pytest.mark.parametrize('value', [
    {'calibration_file': '/srv/private'}, {'steps': [{'response_table': '../outside'}]},
    {'working_directory': 'detector-response.dat'}, {'entrypoint': 'detector-response.dat'},
    {'path': 'unregistered.dat'},
])
def test_plugin_declaration_keeps_path_and_executable_guards(value):
    with pytest.raises(PlannerError, match='CONFIG_PATH_FORBIDDEN'):
        api.check_server_input_paths(value, allowed_files=LAB.configuration_files, file_keys=LAB.configuration_file_keys)


def test_artifact_and_provenance_paths_are_preserved_without_becoming_runtime_inputs():
    api.check_server_input_paths({'payload_refs': {'trace': {'relative_path': 'objects/sha256/ab/data'}},
        'provenance': {'source_file': '/recorded/original/input'}})
    api.check_server_input_paths({'relative_path': 'objects/sha256/ab/data'})
    with pytest.raises(PlannerError, match='CONFIG_PATH_FORBIDDEN'):
        api.check_server_input_paths({'relative_path': 'objects/sha256/../../outside'})


@pytest.mark.parametrize('plugins,accepted', [((), False), ((LAB,), True)])
def test_http_configuration_uses_only_installed_file_declarations(tmp_path, plugins, accepted):
    app = api.create_app(tmp_path, plugins=(*plugins, INSPECTION), allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'test-password-with-length', 'admin', bootstrap=True)
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username': 'operator', 'password': 'test-password-with-length'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        assert client.post('/api/projects', json={'id': 'laboratory'}).status_code == 200
        url = '/api/projects/laboratory'
        fingerprint = client.get(url).json()['fingerprint']
        entity = {'type': 'DataProduct', 'name': 'configured', 'format_id': 'laboratory-1.0',
                  'data': {'detector_file': 'detector-response.dat'}}
        response = client.post(url + '/operations/configure', json={'fingerprint': fingerprint, 'attributes': {'entity': entity}})
        assert response.status_code == (200 if accepted else 400), response.text
        if accepted:
            assert response.json()['result']['data'] == entity['data']
            fingerprint = response.json()['fingerprint']
            # Нестандартный ключ файла относится к плагину и проверяется рекурсивно.
            entity = {**entity, 'name': 'bad-key', 'data': {'steps': [{'response_table': '/srv/private'}]}}
            rejected = client.post(url + '/operations/configure', json={'fingerprint': fingerprint, 'attributes': {'entity': entity}})
            assert rejected.status_code == 400 and rejected.json()['code'] == 'CONFIG_PATH_FORBIDDEN'
        else:
            assert response.json()['code'] == 'CONFIG_PATH_FORBIDDEN'
        assert client.get(url).json()['fingerprint'] == fingerprint
        # Данные, импортированные вне HTTP, повторно проверяются перед операцией.
        project = app.state.store.open('laboratory')
        project.add_item(DataProduct(name='imported', format_id='laboratory-1.0', data={'input_file': 'detector-response.dat'}))
        app.state.store.save('laboratory', project)
        response = client.post(url + '/operations/run_task', json={
            'fingerprint': project.fingerprint(), 'object_name': 'imported', 'attributes': {'task': InspectImported.TASK}})
        assert response.status_code == 400, response.text
        assert response.json()['code'] == ('TASK_READ_ONLY' if accepted else 'CONFIG_PATH_FORBIDDEN')
