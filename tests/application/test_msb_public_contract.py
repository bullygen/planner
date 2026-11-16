"""PDF §§1.1–2, 4: публичный MSB и HTTP ошибки, без физических движков."""

import ast
from pathlib import Path

import msb_arch
import pytest
from msb_arch import Response, ValidationError

import mission_planner
from mission_planner.adapters.web.api import create_app, operation_value
from mission_planner.errors import PlannerError


def test_entire_installed_package_imports_only_root_public_msb_exports():
    """Защитить все уровни от прямых импортов внутренних pipeline/storage классов."""
    root = Path(mission_planner.__file__).parent
    found = []
    for path in root.rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.split('.')[0] == 'msb_arch':
                assert node.module == 'msb_arch', (path, node.lineno, node.module)
                assert all(alias.name in msb_arch.__all__ for alias in node.names), (path, node.lineno)
                found.append(path)
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split('.')[0] == 'msb_arch':
                        assert alias.name == 'msb_arch', (path, node.lineno, alias.name)
                        found.append(path)
    assert found, 'Installed package must contain the actual MSB boundary'


@pytest.mark.parametrize('error_type', sorted({name for name in msb_arch.__all__
    if isinstance(getattr(msb_arch, name), type) and issubclass(getattr(msb_arch, name), ValidationError)}
    | {'KeyError', 'ValueError', 'TypeError'}))
def test_public_validation_errors_preserve_client_error_without_exposing_values(error_type):
    """Имена получены из настоящего public API; секретная строка не проходит в HTTP."""
    response = Response(error='private configuration /srv/private', error_type=error_type)
    with pytest.raises(PlannerError) as captured:
        operation_value(response)
    assert captured.value.code == 'INPUT_INVALID'
    assert '/srv/private' not in str(captured.value)
    assert captured.value.details['error_type'] == error_type


@pytest.mark.parametrize('error_type', ['RuntimeError', 'HandlerError', 'UnknownPluginError', None])
def test_unknown_and_handler_failures_remain_internal_errors(error_type):
    with pytest.raises(PlannerError) as captured:
        operation_value(Response(error='private implementation /srv/private', error_type=error_type))
    assert captured.value.code == 'OPERATION_FAILED'
    assert '/srv/private' not in str(captured.value)


def test_response_value_and_domain_error_code_keep_the_public_contract():
    assert operation_value(Response(status=True, result={'count': 0})) == {'count': 0}
    with pytest.raises(PlannerError) as captured:
        operation_value(Response(error='RESOURCE_UNAVAILABLE: Нет ресурса', error_type='PlannerError'))
    assert captured.value.code == 'RESOURCE_UNAVAILABLE'
    assert captured.value.details == {'structured_details_available': False}


def test_grouped_msb_edit_is_atomic_and_preserves_identity_after_rejection():
    """Связанные start/end меняются вместе; ошибка не оставляет частичную запись."""
    from mission_planner.domain import TimeWindow
    window = TimeWindow(name='window', start_s=1., end_s=3.)
    window.set({'start_s': 10., 'end_s': 12.})
    assert (window.start_s, window.end_s) == (10., 12.)
    identity = window.fingerprint()
    for invalid in ({'start_s': 20., 'end_s': 19.}, {'start_s': 11., 'end_s': 'invalid'}):
        with pytest.raises(ValidationError):
            window.set(invalid)
        assert window.fingerprint() == identity
        assert (window.start_s, window.end_s) == (10., 12.)


@pytest.mark.parametrize('durable', [False, True])
def test_planner_history_reads_success_failure_and_changed_objects(tmp_path, durable):
    """Одинаковое чтение журнала для блокнота и сохранённой сессии."""
    import json

    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import DataProduct, MissionProject, TimeWindow

    project = MissionProject(name='journal-project')
    window = TimeWindow(name='window', start_s=0, end_s=10)
    project.add_item(window)
    path = tmp_path / 'journal.json'
    planner = MissionPlanner(project, plugins=(), journal_path=path if durable else None)
    data = DataProduct(name='input', format_id='literal', data={'value': 1})
    planner.configure(project, entity=data.to_dict())
    assert planner.inspect(window, get='start_s') == 0
    failed = planner.configure(project, entity=data.to_dict(), raise_on_error=False)
    assert not failed.ok
    history = planner.history()
    assert [entry['status'] for entry in history] == [True, True, False]
    assert planner.history(project.name) == [history[0], history[2]]
    assert planner.history(window.name) == [history[1]]
    assert planner.history('unknown-object') == []
    assert [entry['operation'] for entry in planner.history(changed_only=True)] == ['configure']
    if durable:
        assert json.loads(path.read_text()) == history
        reopened = MissionPlanner(MissionProject.from_dict(project.to_dict()), plugins=(), journal_path=path)
        assert reopened.history() == history


@pytest.mark.parametrize('durable', [False, True])
def test_planner_default_replay_and_replay_in_an_independent_project(tmp_path, durable):
    """Реплика получает свои объекты; исходный проект и его журнал не меняются."""
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import DataProduct, MissionProject, TimeWindow

    project = MissionProject(name='replayed-project')
    window = TimeWindow(name='window', start_s=2, end_s=10)
    project.add_item(window)
    planner = MissionPlanner(project, plugins=(), journal_path=tmp_path / 'journal.json' if durable else None)
    assert planner.inspect(window, get='start_s') == 2
    repeated = planner.replay()
    assert not repeated.failed
    assert repeated.output == 2
    planner.configure(project, entity=DataProduct(name='input', format_id='literal', data={'value': 2}).to_dict())
    original, entries = project.to_dict(), planner.history()
    target = MissionProject(name=project.name)
    target.add_item(window.clone())
    replica = MissionPlanner(target, plugins=())
    outcome = replica.replay(planner.journal)
    assert not outcome.failed
    assert replica.project.to_dict() == original
    assert replica.project.get_item('input') is not project.get_item('input')
    replica.project.get_item('input').data['value'] = 9
    assert project.to_dict() == original
    assert planner.history() == entries


def test_super_dispatches_existing_base_handler_for_new_subclass():
    """Расширению не нужен второй dispatcher или новый метод для каждого подтипа."""
    from msb_arch import Super

    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import MissionProject, TimeWindow

    class TaggedWindow(TimeWindow):
        tag: str = 'literal'

    class Duration(Super):
        OPERATION = 'test__duration'

        def _test__duration_timewindow(self, obj, attributes):
            return obj.end_s - obj.start_s

    planner = MissionPlanner(MissionProject(name='dispatch'), plugins=())
    from mission_planner.integration import OperationDescriptor
    descriptor = OperationDescriptor(id=Duration.OPERATION, provider_id='test', provider_version='1.0',
        role='inspection', input_types=(TimeWindow,), result_types=(float, int),
        execution_kind='interactive', side_effect_class='read', permissions=('read',))
    planner.register_operation(Duration(planner), descriptor=descriptor)
    assert planner.test__duration(TaggedWindow(name='child', start_s=1., end_s=3.)) == 2.
    assert planner.metrics.snapshot()


def test_invalid_entity_via_http_does_not_mutate_project(tmp_path):
    """Реальная граница MSB from_dict → Response → HTTP; модели прибора не создаются."""
    from fastapi.testclient import TestClient
    app = create_app(tmp_path, plugins=(), allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('operator', 'test-password-with-length', 'admin', bootstrap=True)
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username': 'operator', 'password': 'test-password-with-length'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        assert client.post('/api/projects', json={'id': 'msb-only'}).status_code == 200
        url = '/api/projects/msb-only'
        before = client.get(url).json()
        response = client.post(url + '/operations/configure', json={'fingerprint': before['fingerprint'],
            'attributes': {'entity': {'type': 'DataProduct', 'name': 'invalid', 'format_id': 'literal', 'data': []}}})
        assert response.status_code == 400, response.text
        assert response.json()['code'] == 'INPUT_INVALID'
        assert client.get(url).json()['fingerprint'] == before['fingerprint']
