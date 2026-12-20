"""PDF §§1.1–2, 4: публичный MSB и HTTP ошибки, без физических движков."""

import ast
from pathlib import Path

import msb_arch
import pytest

from msb_arch import ValidationError

import planner


def test_entire_installed_package_imports_only_root_public_msb_exports():
    """Защитить все уровни от прямых импортов внутренних pipeline/storage классов."""
    root = Path(planner.__file__).parent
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


def test_grouped_msb_edit_is_atomic_and_preserves_identity_after_rejection():
    """Связанные start/end меняются вместе; ошибка не оставляет частичную запись."""
    from planner.domain import TimeWindow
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

    from planner import MissionPlanner
    from planner.domain import DataProduct, MissionProject, TimeWindow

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
    from planner import MissionPlanner
    from planner.domain import DataProduct, MissionProject, TimeWindow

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

    from planner import MissionPlanner
    from planner.domain import MissionProject, TimeWindow

    class TaggedWindow(TimeWindow):
        tag: str = 'literal'

    class Duration(Super):
        OPERATION = 'test__duration'

        def _test__duration_timewindow(self, obj, attributes):
            return obj.end_s - obj.start_s

    planner = MissionPlanner(MissionProject(name='dispatch'), plugins=())
    from planner.integration import OperationDescriptor
    descriptor = OperationDescriptor(id=Duration.OPERATION, provider_id='test', provider_version='1.0',
        role='inspection', input_types=(TimeWindow,), result_types=(float, int),
        execution_kind='interactive', side_effect_class='read', permissions=('read',))
    planner.register_operation(Duration(planner), descriptor=descriptor)
    assert planner.test__duration(TaggedWindow(name='child', start_s=1., end_s=3.)) == 2.
    assert planner.metrics.snapshot()

def test_replay_configured_graph_and_literal_at_strings():
    from copy import deepcopy
    from planner import MissionPlanner
    from planner.domain import DataProduct, MissionProject, PipelineDefinition

    graph = PipelineDefinition(name='workflow', steps={'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}})
    with MissionPlanner(MissionProject(name='example'), plugins=()) as source:
        data = DataProduct(name='input', format_id='user', data={'tags': ['@configure_1', '@@raw']})
        for item in (data, graph):
            source.configure(source.project, entity=item.to_dict())
        journal = source.history()
        saved = deepcopy(journal)
        with MissionPlanner(MissionProject(name='example'), plugins=()) as replica:
            assert not replica.replay(journal).failed
            assert replica.project.to_dict() == source.project.to_dict()
            assert [r['attributes'] for r in replica.history()] == [r['attributes'] for r in journal]
        assert journal == saved


def test_binding_preserves_local_goal_time_and_soft_penalty():
    from planner.domain.formula_constraints import bind_formula, formula_satisfied
    from planner.domain.preferences import action_suitability, bind_preference

    goals = {'local': 'placed'}
    expression = {'kind': 'formula', 'source': 'start >= 2', 'goal_ids': ['local']}
    hard = bind_formula({'kind': 'hard', 'expression': expression}, goals, reference='required', origin_s=17.)
    soft = bind_preference({'kind': 'soft', 'expression': expression | {'unsatisfied_suitability': .2},
        'units': {'suitability': '1'}}, goals, reference='preferred', origin_s=17.)
    assert hard.goal_ids == soft.goal_ids == ('placed',)
    for start, required, score in ((18., False, .2), (19., True, 1.)):
        attributes = dict(start_s=start, duration_s=1., parameters={})
        assert formula_satisfied(hard, **attributes) is required
        assert action_suitability(soft, **attributes) == score
    assert type(soft) is type(hard)
