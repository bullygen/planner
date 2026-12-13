"""Внешний L1: собственные параметры, настоящий evaluator и отказ неверных ответов."""
from copy import deepcopy

import pytest

from planner import MissionPlanner
from planner.runtime.registry import default_registry, engine_spec
from planner.domain import MissionProject, OptimizationResult
from planner.errors import PlannerError
from planner.plugins.outer.optimization.nsga import DecisionCodec
from tests.fixtures.antenna import demo_intent


class ParameterOptimizer:
    """Контроль адаптера с другим параметром; физические оценки не подменяются."""

    SCENARIOS = ('antennaarray',)

    def __init__(self):
        self.calls = 0
        self.change_result = lambda result: result
        self.spec = engine_spec(type(self), 'outer', 'external-parameter-test', optimizer_modes={
            'pareto': {'type': 'object', 'properties': {
                'exposure_s': {'type': 'number', 'minimum': 20, 'maximum': 25}},
                'required': ['exposure_s'], 'additionalProperties': False}})

    def optimize(self, intent, variables, evaluator, directory, *, exposure_s, mode, control, progress):
        self.calls += 1
        if control:
            control()
        evaluation = evaluator(DecisionCodec(intent, variables).decode([exposure_s]))
        points = [{'objectives': evaluation.objectives, 'objective_units': evaluation.objective_units,
                   'schedule': evaluation.schedule.name}] if evaluation.feasible else []
        if progress:
            progress({'evaluated': 1})
        return self.change_result({'front': points, 'objective_units': evaluation.objective_units,
                                   'evaluation_count': 1, 'feasible_count': int(evaluation.feasible)})


def context(tmp_path, *, engine=None, control=None, progress=None):
    engine = engine or ParameterOptimizer()
    registry = default_registry()
    registry.register(engine)
    intent = demo_intent(scan_count=1)
    intent.scenario.profile.outer = engine.spec.plugin_id
    variable = {'kind': 'duration', 'goal_id': intent.goals.get_items()[0].name, 'bounds': [20, 25]}
    project = MissionProject(name='external-optimizer')
    project.add_item(intent)
    planner = MissionPlanner(project, registry=registry, run_directory=tmp_path,
                             control=control, progress=progress)
    return planner, intent, [variable], planner.registry.get('outer', engine.spec.plugin_id)


def test_external_optimizer_receives_own_parameters_and_real_evaluator(tmp_path):
    progress = []
    planner, intent, variables, engine = context(tmp_path, progress=progress.append)
    before = intent.to_dict()
    result = planner.optimize(intent, variables=variables, parameters={'exposure_s': 20})
    assert isinstance(result, OptimizationResult)
    assert engine.calls == 1 and progress == [{'evaluated': 1}]
    assert result.results['front'][0]['objectives']['scheduled_time'] == 20
    assert result.results['front'][0]['objective_units']['scheduled_time'] == 's'
    assert intent.to_dict() == before
    assert planner.project.get_item(result.name) is result


@pytest.mark.parametrize('attributes,code', [
    ({'parameters': {'exposure_s': 19}}, '0809_OPTIMIZER_PARAMETERS_INVALID'),
    ({'parameters': {'exposure_s': float('nan')}}, '0788_OPERATION_DATA_INVALID'),
    ({'parameters': {'exposure_s': 20, 'unknown': 1}}, '0809_OPTIMIZER_PARAMETERS_INVALID'),
    ({'parameters': {'exposure_s': 20, 'evaluator': 'replacement'}}, '0809_OPTIMIZER_PARAMETERS_INVALID'),
    ({'parameters': None}, '0797_OPERATION_PARAMETERS_INVALID'),
    ({'parameters': {'exposure_s': 20}, 'generations': 2}, '0809_OPTIMIZER_PARAMETERS_INVALID'),
    ({'parameters': {'exposure_s': 20}, 'mode': 'sensitivity'}, '0807_OPTIMIZER_MODE_UNAVAILABLE'),
    ({'parameters': {'exposure_s': 20}, 'mode': ['pareto']}, '0797_OPERATION_PARAMETERS_INVALID'),
    ({'parameters': {'exposure_s': 20}, 'variables': []}, '0806_OPTIMIZER_INPUT_INVALID'),
    ({'parameters': {'exposure_s': 20}, 'configurations': []}, '0806_OPTIMIZER_INPUT_INVALID'),
    ({'exposure_s': 20}, '0797_OPERATION_PARAMETERS_INVALID'),
])
def test_invalid_request_is_rejected_before_algorithm_or_evaluation(tmp_path, attributes, code):
    planner, intent, variables, engine = context(tmp_path)
    request = {'variables': variables, **attributes}
    response = planner.optimize(intent, **request, raise_on_error=False)
    assert not response.ok and response.error_type == 'PlannerError'
    assert response.error.startswith(code + ':')
    assert engine.calls == 0
    assert len(planner.project.get_items()) == 1


@pytest.mark.parametrize('damage', [
    lambda result: [],
    lambda result: {**result, 'evaluation_count': 0},
    lambda result: {**result, 'feasible_count': True},
    lambda result: {**result, 'objective_units': {}},
    lambda result: {**result, 'front': [{'schedule': 'unknown', 'objectives': {}, 'objective_units': {}}]},
    lambda result: {**result, 'extra': float('nan')},
    lambda result: {**result, 'front': [{**result['front'][0], 'schedule': ''}]},
    lambda result: {**result, 'front': [{**result['front'][0], 'objectives': {
        **result['front'][0]['objectives'], 'scheduled_time': None}}]},
])
def test_bad_external_result_cannot_be_saved_as_optimization(tmp_path, damage):
    engine = ParameterOptimizer()
    engine.change_result = damage
    planner, intent, variables, engine = context(tmp_path, engine=engine)
    response = planner.optimize(intent, variables=variables, parameters={'exposure_s': 20}, raise_on_error=False)
    assert not response.ok and response.error_type == 'PlannerError'
    assert response.error.startswith('0810_OPTIMIZER_RESULT_INVALID:')
    assert engine.calls == 1
    assert not any(isinstance(item, OptimizationResult) for item in planner.project.get_items())


def test_declared_parameter_must_be_accepted_by_python_method(tmp_path):
    engine = ParameterOptimizer()
    engine.spec.capabilities['optimizer_modes']['pareto']['properties']['extra'] = {'type': 'integer'}
    planner, intent, variables, engine = context(tmp_path, engine=engine)
    response = planner.optimize(intent, variables=variables, parameters={'exposure_s': 20, 'extra': 1}, raise_on_error=False)
    assert not response.ok and response.error.startswith('0805_OPTIMIZER_CONTRACT_INVALID:')
    assert engine.calls == 0


@pytest.mark.parametrize('modes', [None, {}, {'pareto': {}}, {'pareto': {'type': 'object', 'properties': {'mode': {}}}},
                                 {'sensitivity': {'type': 'object'}}, {'single': {'type': 'object'}}])
def test_registry_rejects_missing_or_inconsistent_outer_contract(modes):
    engine = ParameterOptimizer()
    engine.spec.capabilities['optimizer_modes'] = deepcopy(modes)
    with pytest.raises(PlannerError, match='OPTIMIZER_CONTRACT_INVALID'):
        default_registry().register(engine)


def test_cancellation_stops_before_external_algorithm(tmp_path):
    def cancelled():
        raise PlannerError('COMPUTE_CANCELLED', 'Остановлено вызывающей стороной')
    planner, intent, variables, engine = context(tmp_path, control=cancelled)
    response = planner.optimize(intent, variables=variables, parameters={'exposure_s': 20}, raise_on_error=False)
    assert not response.ok and response.error.startswith('0000_EXTERNAL_ERROR: [COMPUTE_CANCELLED]')
    assert engine.calls == 0


def test_legacy_builtin_parameters_are_equivalent_and_conflicts_rejected(tmp_path):
    intent = demo_intent(scan_count=1)
    project = MissionProject(name='parameter-compatibility')
    project.add_item(intent)
    planner = MissionPlanner(project, run_directory=tmp_path)
    variables = [{'kind': 'duration', 'goal_id': intent.goals.get_items()[0].name, 'bounds': [20, 25]}]
    original = planner.optimize(intent, variables=variables, generations=1, population=4)
    repeated = planner.optimize(intent, variables=variables, parameters={'generations': 1, 'population': 4})
    assert repeated.to_dict() == original.to_dict()
    response = planner.optimize(intent, variables=variables, generations=2,
                                parameters={'generations': 1}, raise_on_error=False)
    assert not response.ok and response.error.startswith('0808_OPTIMIZER_PARAMETERS_CONFLICT:')


def test_sensitivity_uses_control_and_reports_each_configuration(tmp_path):
    intent = demo_intent(scan_count=1)
    project = MissionProject(name='sensitivity-control')
    project.add_item(intent)
    calls, progress = [], []
    planner = MissionPlanner(project, run_directory=tmp_path,
                             control=lambda: calls.append(True), progress=progress.append)
    result = planner.optimize(intent, mode='sensitivity', configurations=[{'changes': [], 'regressors': [1]}])
    assert result.results['records'][0]['feasible']
    assert calls and progress == [{'configuration': 1, 'budget': 1}]


def test_script_scores_cached_physics_before_front_registration(tmp_path):
    import astropy.units as u
    from planner.integration import Module

    planner, candidate, _, _ = context(tmp_path)
    intent = candidate.clone()
    intent.scenario.config['objectives'] = [
        dict(name='duration', source='script', metric='integration', direction='max', unit='ms'),
        dict(name='stations', source='script', metric='participants', direction='max', unit='1')]
    engine = Module('script-test', 'L1', lambda _, search: search, ('antennaarray',)).engine()
    calls = []

    def evaluate(point):
        calls.append(planner.evaluate(point))
        return calls[-1]

    def score(physical):
        action = physical.twin.executed_actions[0]
        physical.schedule.name = 'changed'
        return {'duration': action.duration_s * u.s, 'stations': (len(action.resources), '1')}

    response = planner.evaluate(intent, raise_on_error=False)
    assert not response.ok and 'OBJECTIVE_INVALID' in response.error
    assert 'schedule' not in planner.metrics.snapshot()
    original = engine.context(candidate, 'optimize', evaluator=evaluate, directory=tmp_path)
    raw = original.evaluate(candidate)
    edited = raw.clone()
    edited.objectives['scheduled_time'] += 1
    with pytest.raises(PlannerError, match='OPTIMIZER_RESULT_INVALID'):
        original.front([edited])
    search = engine.context(intent, 'optimize', evaluator=evaluate, directory=tmp_path)
    with pytest.raises(PlannerError, match='OBJECTIVE_INVALID'):
        search.evaluate(candidate)
    selected = search.evaluate(candidate, score=score)
    result = search.front([selected])
    assert result['evaluation_count'] == 1
    assert result['front'][0]['objectives'] == {'duration': 25000., 'stations': 3.}
    assert result['objective_units'] == {'duration': 'ms', 'stations': '1'}
    assert result['front'][0]['schedule'] == raw.schedule.name != 'changed'
    assert raw.objectives['scheduled_time'] == 25.
    with pytest.raises(PlannerError, match='OPTIMIZER_RESULT_INVALID'):
        search.front([raw])
    selected.objectives['duration'] += 1
    with pytest.raises(PlannerError, match='OPTIMIZER_RESULT_INVALID'):
        search.front([selected])
    for invalid, reason in [(None, 'OBJECTIVE_UNAVAILABLE'), (1, 'OBJECTIVE_INVALID'),
                            (1 * u.K, 'UNIT_INCOMPATIBLE'), ((float('nan'), 's'), 'METRIC_VALUE_INVALID')]:
        with pytest.raises(PlannerError, match=reason):
            search.evaluate(candidate, score=lambda _: {'stations': (3, '1'), 'duration': invalid}
                            if invalid is not None else {})
    rejected = search.evaluate(candidate, score=lambda _: None)
    assert not rejected.feasible and not rejected.objectives
    assert search.front([])['feasible_count'] == 0
    with pytest.raises(PlannerError, match='OPTIMIZER_RESULT_INVALID'):
        search.front([rejected])
    assert original.evaluate(candidate).to_dict() == raw.to_dict()
    assert len(calls) == 1
    planner.close()
