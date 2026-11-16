"""One L1 parameter interface for user-selected actions in different domains."""

from types import SimpleNamespace

import pytest

from mission_planner.domain import Action, EngineProfile, ExperimentIntent, Goals, ObservationGoal, ScenarioSnapshot, ScheduleCandidate
from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec


def intent():
    scene = ScenarioSnapshot(name='inputs', scenario='user-system', epoch_utc='2026-01-01T00:00:00Z',
                             horizon_s=20., time_quantum_s=1., profile=EngineProfile(name='user-modules'))
    goals = Goals(name='requests')
    for name, kind, resource in [('observe', 'science_scan', 'antenna'), ('transmit', 'downlink', 'radio')]:
        goals.add(ObservationGoal(name=name, kind=kind, target_id='target', duration_s=1., resources=[resource],
                                  parameters={'gain': 1., 'mode': {'label': 'a', 'power_w': 2.}}))
    return ExperimentIntent(name='experiment', scenario=scene, goals=goals)


def test_numeric_parameter_has_no_domain_or_batch_requirement():
    source = intent()
    codec = DecisionCodec(source, [{'kind': 'goal_parameter', 'goal_ids': ['observe', 'transmit'],
                                    'path': ['gain'], 'bounds': [1., 3.]}])
    result = codec.decode([2.5])
    assert [goal.parameters['gain'] for goal in result.goals.get_items()] == [2.5, 2.5]
    assert [goal.parameters['gain'] for goal in source.goals.get_items()] == [1., 1.]


def test_explicit_parameter_choice_preserves_other_action_and_reads_executed_value():
    source = intent()
    codec = DecisionCodec(source, [{'kind': 'goal_choice', 'goal_id': 'transmit', 'path': ['mode'],
        'type': 'int', 'bounds': [0, 1], 'choices': [{'label': 'a', 'power_w': 2.}, {'label': 'b', 'power_w': 5.}]}])
    result = codec.decode([1])
    assert result.goals.get('observe').parameters['mode']['label'] == 'a'
    goal = result.goals.get('transmit')
    assert goal.parameters['mode'] == {'label': 'b', 'power_w': 5.}
    schedule = ScheduleCandidate(name='executed', scenario=result.scenario, goals=result.goals,
        actions=[Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                        duration_s=goal.duration_s, start_s=0., resources=goal.resources, parameters=goal.parameters)])
    assert codec.repaired([0], SimpleNamespace(feasible=True, schedule=schedule)).tolist() == [1.]
    with pytest.raises(PlannerError, match='DECISION_INVALID'):
        codec.decode([-1])


def test_missing_parameter_is_rejected_before_outer_search():
    with pytest.raises(PlannerError, match='DECISION_INVALID'):
        DecisionCodec(intent(), [{'kind': 'goal_parameter', 'goal_id': 'observe', 'path': ['unknown'], 'bounds': [0., 1.]}])
