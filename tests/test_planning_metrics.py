"""Критерии расписания и выбор сети без научного генератора или модели задержек."""

from types import SimpleNamespace as NS

import pytest

from mission_planner.app.extensions import ApplicationPlugin, planning_metric_values
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import Action, MissionProject, ScheduleCandidate
from mission_planner.errors import PlannerError
from mission_planner.operations.workflow import configured_science, objective_values
from mission_planner.plugins.scheduler.planning_metrics import schedule_metrics
from mission_planner.scenarios.antennaarray import demo_intent


def schedule():
    intent = demo_intent(scan_count=2)
    actions = [Action(name='a', goal_id='scan-0', kind='science_scan', target_id='source-a',
                      start_s=0., duration_s=2., resources=['r1', 'r2']),
               Action(name='b', goal_id='scan-1', kind='science_scan', target_id='source-b',
                      start_s=3., duration_s=3., resources=['r1', 'r2', 'r3']),
               Action(name='slew', goal_id='move', kind='slew', target_id='unobserved',
                      start_s=2., duration_s=1., resources=['r1'])]
    return ScheduleCandidate(name='schedule', scenario=intent.scenario, goals=intent.goals, actions=actions)


def test_scheduling_criteria_count_only_selected_actions_and_resource_use():
    values = schedule_metrics(schedule())
    assert values == {'scheduled_actions': (2, '1'), 'scheduled_time_s': (5., 's'),
                      'resource_time_s': (13., 's'), 'resource_count': (3, '1'), 'target_count': (2, '1')}
    assert objective_values(schedule(), None, None) == {'scheduled_time': 5., 'station_time': 13., 'targets': 2.}


def test_empty_schedule_has_measured_zero_assignments():
    value = schedule()
    value.actions = []
    assert all(measurement[0] == 0 for measurement in schedule_metrics(value).values())


@pytest.mark.parametrize('configuration', [{}, {'action_kinds': []}, {'action_kinds': ['a', 'a']},
                                         {'action_kinds': ['a'], 'unknown': True}])
def test_selection_must_be_explicit_and_unambiguous(configuration):
    value = schedule()
    value.scenario.config['planning_metrics'] = configuration
    with pytest.raises(PlannerError, match='PLANNING_METRICS_INVALID'):
        schedule_metrics(value)


def test_external_provider_declares_units_and_runs_once_per_evaluation():
    value, calls = schedule(), []
    value.scenario.config['objectives'] = [
        {'name': 'energy', 'source': 'planning', 'metric': 'energy', 'unit': 'kJ', 'direction': 'min'},
        {'name': 'time', 'source': 'planning', 'metric': 'duration', 'unit': 'min', 'direction': 'max'}]
    def provide(candidate):
        calls.append(candidate.name)
        return {'energy': (1500., 'J'), 'duration': (120., 's')}
    plugin = ApplicationPlugin(name='fixture', planning_metric_providers=(provide,))
    assert objective_values(value, None, None, plugins=(plugin,)) == {'energy': 1.5, 'time': 2.}
    assert calls == ['schedule']
    with pytest.raises(PlannerError, match='PLANNING_METRICS_INVALID'):
        planning_metric_values(value, (plugin, plugin))


@pytest.mark.parametrize('scenario', ['antennaarray', 'spacecraft', 'svlbi'])
def test_default_profiles_do_not_resolve_scientific_engines(scenario):
    from importlib import import_module
    intent = import_module('mission_planner.scenarios.' + scenario).demo_intent(scan_count=1)
    def forbidden(*args):
        pytest.fail('Default profile must not resolve a scientific engine')
    assert configured_science(NS(resolve=forbidden), intent.scenario) == (None, None)
    assert 'science' not in intent.scenario.config
    assert not any(spec['source'] == 'science' for spec in intent.scenario.config['objectives'])


def test_tiny_network_evaluation_has_schedule_objectives_without_l4(monkeypatch, tmp_path):
    from mission_planner.plugins.science.antennaarray import EopObservationEngine
    def forbidden(*args):
        pytest.fail('No delay model or scientific generator may be called')
    monkeypatch.setattr(EopObservationEngine, 'generate', forbidden)
    planner = MissionPlanner(MissionProject(name='planning-only'), run_directory=tmp_path / 'run')
    intent = demo_intent(scan_count=1)
    evaluation = planner.evaluate(intent)
    assert evaluation.feasible and evaluation.science is None
    assert evaluation.objectives == {'scheduled_time': 25., 'station_time': 75., 'targets': 1.}
    from copy import deepcopy
    intent.scenario.config['stations'].append(dict(deepcopy(intent.scenario.config['stations'][0]), station_id='fourth'))
    choices = [['synthetic-0', 'synthetic-1', 'synthetic-2'], ['synthetic-0', 'synthetic-1', 'synthetic-2', 'fourth']]
    result = planner.optimize(intent, variables=[{'kind': 'station_subset_choice', 'goal_id': 'scan-0',
        'type': 'int', 'bounds': [0, 1], 'choices': choices}], generations=1, population=4)
    assert result.results['front']
    assert all(point['objectives']['station_time'] == 75. for point in result.results['front'])
    import json
    saved = list((tmp_path / 'run').glob('**/evaluations/*.json'))
    assert saved
    assert all(json.loads(path.read_text())['evaluation']['science'] is None for path in saved)
