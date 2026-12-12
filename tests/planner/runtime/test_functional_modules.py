"""Функции ячейки и установленного пакета используют одни MSB операции и реальный антенный L3."""
from copy import deepcopy

import pytest

from planner import MissionPlanner
from planner.domain import Action, MissionProject
from planner.errors import PlannerError
from planner.integration import Module, notebook_plugins, plugin
from planner.plugins.twin.antenna.antennaarray import AntennaTwin
from tests.fixtures.antenna import demo_intent


def action(intent, start):
    goal = intent.goals.get_items()[0]
    return Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
        start_s=start, duration_s=goal.duration_s, resources=goal.resources, parameters=goal.parameters)


def solve(intent, context):
    """Разместить один скан в явно заданное время."""
    return [action(intent, context.parameters['start_s'])]


PARAMETERS = {'type': 'object', 'properties': {'start_s': {'type': 'number', 'default': 60., 'minimum': 0}},
              'additionalProperties': False}


def planner_for(modules, *, directory=None, **plugin_options):
    intent = demo_intent(scan_count=1)
    for module in modules:
        key = {'L1': 'outer', 'L2': 'scheduler', 'L3': 'twin',
               'L4.generate': 'observation', 'L4.infer': 'science'}[module.level]
        setattr(intent.scenario.profile, key, module.name)
    project = MissionProject(name='functional-modules')
    project.add_item(intent)
    return MissionPlanner(project, plugins=notebook_plugins(*modules, **plugin_options), run_directory=directory), intent


def test_one_function_gets_plan_check_repair_and_selected_twin():
    definition = Module('one-function', 'L2', solve, ('antennaarray',), parameters=PARAMETERS)
    planner, intent = planner_for([definition])
    before = intent.to_dict()
    plan = planner.schedule(intent)
    assert plan.status == 'FEASIBLE'
    assert plan.diagnostics['dynamic_twin']['plugin_id'] == 'antenna'
    assert planner.check(plan).checked_hash == plan.checked_hash
    assert planner.repair(plan).status == 'FEASIBLE'
    assert intent.to_dict() == before
    assert planner.registry.get('scheduler', definition.name).twin is None


def bridge(query, context):
    """Единственная связь двух API: аргументы callback -> типовая программа -> ответ L3."""
    start, = query.args
    trial = context.schedule([action(context.source, start)])
    return context.simulate(trial).success


def solve_with_oracle(intent, context):
    assert context.oracle(60.)
    return [action(intent, 60.)]


def test_one_bridge_function_calls_the_selected_real_model():
    definition = Module('oracle-solver', 'L2', solve_with_oracle, ('antennaarray',), oracle=bridge)
    planner, intent = planner_for([definition])
    result = planner.evaluate(intent)
    assert result.feasible and result.twin.success
    assert result.schedule.diagnostics['module']['oracle_calls'] == 1
    assert result.schedule.diagnostics['module']['oracle_model_calls'] == 1
    assert result.schedule.diagnostics['dynamic_twin']['plugin_id'] == 'antenna'


def run_twin(schedule, context):
    """Контроль реального движения штатной антенной библиотеки через функциональный L3."""
    return AntennaTwin().simulate_nominal(schedule, seed=context.seed)


def test_functional_l3_is_selected_during_oracle_and_final_check():
    solver = Module('oracle-solver', 'L2', solve_with_oracle, ('antennaarray',), oracle=bridge)
    twin = Module('functional-antenna', 'L3', run_twin, ('antennaarray',))
    planner, intent = planner_for([solver, twin])
    result = planner.evaluate(intent)
    assert result.feasible and result.twin.success
    assert result.schedule.diagnostics['dynamic_twin']['plugin_id'] == twin.name
    assert result.schedule.diagnostics['module']['oracle_model_calls'] == 1


def test_function_adapter_does_not_double_count_an_instrumented_library():
    from planner.ports.execution_measurements import measure_engine_calls
    twin = Module('functional-antenna', 'L3', run_twin, ('antennaarray',))
    solver = Module('one-function', 'L2', solve, ('antennaarray',), parameters=PARAMETERS)
    planner, intent = planner_for([solver, twin])
    plan = planner.schedule(intent)
    with measure_engine_calls() as counts:
        execution = planner.simulate(plan)
    assert execution.success
    assert counts['l3_simulator_calls']['attempts'] == 1


def test_forecast_requires_explicit_support():
    twin = Module('full-only', 'L3', run_twin, ('antennaarray',)).engine()
    from planner.plugins.scheduler.checker import check_schedule
    intent = demo_intent(scan_count=1)
    from planner.domain import ScheduleCandidate
    trial = check_schedule(ScheduleCandidate(name='trial', scenario=intent.scenario, goals=intent.goals,
        actions=[action(intent, 60.)]))
    with pytest.raises(PlannerError, match='TWIN_FORECAST_UNSUPPORTED'):
        twin.forecast_prefix(trial)


def generate(execution, context):
    """Буквальный контроль оформления данных, не модель научного измерения."""
    return context.dataset(records=[{'exposure_s': item.duration_s} for item in execution.executed_actions])


def infer(dataset, context):
    """Буквальная сумма экспозиций для проверки контракта, не оценка потока."""
    return context.science(metrics={'exposure': sum(row['exposure_s'] for row in dataset.records)},
                           units={'exposure': 's'}, fidelity='literal_contract_test')


def test_two_l4_functions_use_shared_output_builders_and_validation():
    observer = Module('one-generator', 'L4.generate', generate, ('antennaarray',), observation_kinds=('science_scan',))
    science = Module('one-inference', 'L4.infer', infer, ('antennaarray',))
    planner, intent = planner_for([observer, science])
    result = planner.evaluate(intent)
    assert result.feasible and result.science.metrics == {'exposure': 25.}
    assert result.science.provenance['l4_call']['engine']['plugin_id'] == science.name


def optimize(intent, context):
    """Одна настоящая оценка для проверки оформления L1; не утверждение об оптимуме."""
    first = context.evaluate(intent)
    assert context.evaluate(intent).to_dict() == first.to_dict()
    return context.front([first], search='single-evaluation-control')


def test_l1_function_gets_cache_counters_and_units(tmp_path):
    outer = Module('one-optimizer', 'L1', optimize, ('antennaarray',))
    calls = []
    start, calibration = 60., 1

    def place(intent, context):
        calls.append((start, calibration))
        return [action(intent, start)]

    scheduler = Module('from-project', 'L2', place, ('antennaarray',))
    planner, intent = planner_for([outer, scheduler], directory=tmp_path,
        evaluation_inputs=lambda intent: {'start': start},
        provenance_inputs=lambda **kwargs: {'calibration': calibration})

    def run():
        result = planner.optimize(intent, variables=[{'kind': 'duration', 'goal_id': 'scan-0', 'bounds': [20., 25.]}])
        assert result.results['evaluation_count'] == result.results['feasible_count'] == 1
        assert result.results['front'][0]['objectives']['scheduled_time'] == 25.
        assert result.results['objective_units']['scheduled_time'] == 's'
        return result.results['front'][0]['cache_key']

    first = run()
    assert run() == first
    start = 65.
    second = run()
    calibration = 2
    assert len({first, second, run()}) == 3
    assert calls == [(60., 1), (65., 1), (65., 2)]


def test_module_parameters_are_validated_before_call():
    definition = Module('one-function', 'L2', solve, ('antennaarray',), parameters=PARAMETERS)
    planner, intent = planner_for([definition])
    for settings in ({definition.name: {'start_s': -1}}, {definition.name: None}, []):
        intent.scenario.config['module_parameters'] = settings
        before = intent.to_dict()
        with pytest.raises(PlannerError, match='MODULE_PARAMETERS_INVALID'):
            definition.use(intent)
        assert intent.to_dict() == before
        response = planner.schedule(intent, raise_on_error=False)
        assert not response.ok and '0728_MODULE_PARAMETERS_INVALID' in response.error


def test_initial_locked_actions_are_exposed_and_preserved():
    definition = Module('one-function', 'L2', solve, ('antennaarray',), parameters=PARAMETERS)
    planner, intent = planner_for([definition])
    plan = planner.schedule(intent).clone()
    plan.actions[0].locked = True
    plan = planner.check(plan)
    def repair(source, context):
        assert context.operation == 'repair'
        assert context.fixed_actions[0].to_dict() == plan.actions[0].to_dict()
        return context.schedule([])
    engine = planner.registry.get('scheduler', definition.name)
    from dataclasses import replace
    engine.module = replace(definition, run=repair)
    assert planner.repair(plan).actions[0].to_dict() == plan.actions[0].to_dict()


def test_l2_function_may_not_drop_the_input_goal():
    def wrong(source, context):
        result = context.schedule([])
        from planner.domain import Goals
        result.goals = Goals(name='none')
        return result
    planner, intent = planner_for([Module('bad', 'L2', wrong, ('antennaarray',))])
    response = planner.schedule(intent, raise_on_error=False)
    assert not response.ok and '1131_SCHEDULER_GOALS_CHANGED' in response.error


def test_notebook_function_without_a_source_file_is_supported():
    namespace = {'action': action}
    exec(compile('def local_solver(intent, context):\n    return [action(intent, 60.)]\n', '<notebook-cell>', 'exec'), namespace)
    module = Module('notebook-only', 'L2', namespace['local_solver'], ('antennaarray',))
    planner, intent = planner_for([module])
    assert planner.schedule(intent).status == 'FEASIBLE'
    assert module.implementation()['run']['origin'] == 'notebook'


def test_entry_point_can_export_plugin_object_without_a_factory(monkeypatch):
    from types import SimpleNamespace
    from planner.runtime import extensions
    definition = Module('installed-function', 'L2', solve, ('antennaarray',), parameters=PARAMETERS)
    value = plugin(definition, name='installed-functions')
    monkeypatch.setattr(extensions, 'entry_points', lambda **kwargs:
        [SimpleNamespace(name='functions', value='my_module:plugin', load=lambda: value)])
    project = MissionProject(name='entry-point-object')
    intent = demo_intent(scan_count=1)
    intent.scenario.profile.scheduler = definition.name
    project.add_item(intent)
    planner = MissionPlanner(project)
    assert planner.schedule(intent).status == 'FEASIBLE'


def test_supported_modes_and_declared_defaults_are_not_mutated():
    schema = deepcopy(PARAMETERS)
    module = Module('one-function', 'L2', solve, ('antennaarray',), parameters=schema)
    planner, intent = planner_for([module])
    planner.schedule(intent)
    assert schema == PARAMETERS
    outer = Module('one-optimizer', 'L1', optimize, ('antennaarray',))
    assert set(outer.engine().spec.capabilities['optimizer_modes']) == {'pareto'}


@pytest.mark.parametrize(('level', 'field'), [
    ('L1', 'outer'), ('L2', 'scheduler'), ('L3', 'twin'),
    ('L4.generate', 'observation'), ('L4.infer', 'science'), ('L5', 'training_module'),
])
def test_select_module_in_experiment(level, field):
    intent = demo_intent(scan_count=1)
    module = Module('test-module', level, solve, ('antennaarray',), parameters=PARAMETERS,
                    predict=solve if level == 'L5' else None)
    config = intent.scenario.config
    config['module_parameters'] = {'another': {'start_s': 10}}
    original = intent.to_dict()
    with pytest.raises(PlannerError, match='MODULE_PARAMETERS_INVALID'):
        module.use(intent, start_s=-3)
    assert intent.to_dict() == original
    module.use(intent, start_s=20)
    selected = config[field] if level == 'L5' else getattr(intent.scenario.profile, field)
    assert selected == module.name
    assert config['module_parameters'] == {'another': {'start_s': 10}, module.name: {'start_s': 20}}
    module.use(intent)
    assert config['module_parameters'][module.name] == {'start_s': 20}
