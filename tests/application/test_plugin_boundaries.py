"""Границы расширения: неизвестный прибор, общий MSB шаг и сохранённые изменения."""
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from msb_arch import Super

from mission_planner.app.extensions import ApplicationPlugin, validate_plugins
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.registry import EngineRegistry
from mission_planner.domain import MissionProject
from mission_planner.domain.decision_changes import decision_changes
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.ports.tasks import ScenarioTask
from application.test_evaluation_measurements import setup


class ReadFixture(ScenarioTask):
    TASK = 'fixture_read'
    READ_ONLY = True

    def run_missionproject(self, obj, attributes):
        return {'name': obj.name, 'value': attributes['value']}


def test_extension_adds_task_without_new_msb_operation_or_builtin_engines():
    plugin = ApplicationPlugin(name='test.lab', tasks=(ReadFixture,))
    planner = MissionPlanner(MissionProject(name='lab'), registry=EngineRegistry(plugins=(plugin,)))
    assert planner.registry.engines == {}
    assert not issubclass(ReadFixture, Super)
    assert 'fixture_read' not in planner.describe_operations()
    assert 'antenna_report' not in planner.describe_operations()
    assert planner.run_task(planner.project, task='fixture_read', value=17) == {'name': 'lab', 'value': 17}
    assert planner.registry.describe_tasks()['fixture_read']['read_only'] is True
    with pytest.raises(PlannerError, match='PLUGIN_TASK_DUPLICATE'):
        validate_plugins((plugin, ApplicationPlugin(name='duplicate', tasks=(ReadFixture,))))


def test_new_instrument_id_roundtrips_and_unsupported_engine_is_rejected():
    planner, intent = setup()
    snapshot = intent.scenario.clone()
    snapshot.scenario = 'laboratory.detector'
    assert type(snapshot).from_dict(snapshot.to_dict()).scenario == 'laboratory.detector'
    with pytest.raises(PlannerError, match='ENGINE_SCENARIO_MISMATCH'):
        planner.registry.resolve('twin', snapshot)


def test_changed_fields_use_actions_not_echoed_decisions_and_keep_null_distinct():
    planner, intent = setup()
    plan = planner.registry.get('scheduler', 'gds').plan(intent)
    action = plan.actions[0]
    intent.decisions = {'preferred_starts_s': {action.goal_id: action.start_s+3},
                        'nullable': None, 'nested': {'changed': 1}}
    plan.repaired_decisions = {'preferred_starts_s': {action.goal_id: action.start_s+3},
                              'nested': {'changed': 2}, 'added': None}
    intent.provenance['decision_variables'] = [{'kind': 'config', 'path': ['coefficient']}]
    intent.scenario.config['coefficient'] = 3
    plan.scenario.config['coefficient'] = 4
    report = decision_changes(intent, plan)
    rows = {tuple(row['path']): row for row in report['entries']}
    start = rows['decisions', 'preferred_starts_s', action.goal_id]
    assert start['after'] == action.start_s and start['before'] == action.start_s+3
    assert start['unit'] == 's'
    assert rows['decisions', 'nullable']['before_present'] and not rows['decisions', 'nullable']['after_present']
    assert rows['decisions', 'added']['after_present'] and rows['decisions', 'added']['after'] is None
    assert rows['scenario', 'config', 'coefficient']['after'] == 4
    assert report['schedule_hash'] == schedule_hash(plan)


def test_decision_report_compares_opaque_instrument_parameters():
    """Новый прибор не добавляет свои ключи в общий domain для отчёта L1/L2."""
    planner, intent = setup()
    plan = planner.registry.get('scheduler', 'gds').plan(intent)
    from mission_planner.domain import ObservationGoal
    action = plan.actions[0]
    intent.goals.add(ObservationGoal(name=action.goal_id, kind=action.kind,
        target_id=action.target_id, duration_s=action.duration_s, resources=action.resources))
    goal = intent.goals.get(action.goal_id)
    goal.parameters['instrument_setting'] = {'voltage': 1., 'mode': 'A'}
    action.parameters['instrument_setting'] = {'voltage': 2., 'mode': 'A'}
    rows = decision_changes(intent, plan)['entries']
    changed = next(row for row in rows if row['path'] == ['goals', goal.name, 'parameters', 'instrument_setting', 'voltage'])
    assert changed['before'] == 1. and changed['after'] == 2. and changed['unit'] is None
    assert changed['action_ids'] == [action.name]
    assert not any(row['path'][-1] == 'mode' for row in rows)


def test_evaluate_saves_deterministic_comparison_and_report_preserves_unknown_scalar():
    planner, intent = setup()
    intent.decisions = {'preferred_starts_s': {'g0': 3.}}
    first = planner.evaluate(intent)
    second = planner.evaluate(intent)
    assert first.name == second.name
    report = planner.run_task(first, task='antenna_report')
    assert report['decision_changes_status'] == 'saved'
    assert report['feasibility']['repair_distance'] is None
    assert report['decision_changes']['entries']
    clone = first.clone()
    clone.provenance['decision_changes']['schedule_hash'] = 'wrong'
    from mission_planner.scenarios.antenna.antenna_report import antenna_plan_report
    with pytest.raises(PlannerError, match='REPORT_SOURCE_MISMATCH'):
        antenna_plan_report(clone)


def test_plugin_tree_has_computation_levels_training_and_experiments():
    root = Path('src/mission_planner/plugins')
    assert {p.name for p in root.iterdir() if p.is_dir() and p.name != '__pycache__'} == {
        'outer', 'scheduler', 'twin', 'science', 'training', 'experiment'}
    for layer in ('outer', 'scheduler', 'twin', 'science', 'experiment'):
        assert all((root / layer / domain / '__init__.py').is_file() for domain in ('antenna', 'spacecraft'))
        assert not list((root / layer).glob('spacecraft*.py'))
        assert not list((root / layer).glob('antenna*.py'))
    # Обучение разделено на общий контракт и конкретную архитектуру;
    # предметные признаки располагаются внутри её окружения.
    assert (root / 'training' / 'core' / '__init__.py').is_file()
    for domain in ('antenna', 'spacecraft'):
        assert (root / 'training' / 'graph_transformer' / 'environment' / domain / '__init__.py').is_file()
