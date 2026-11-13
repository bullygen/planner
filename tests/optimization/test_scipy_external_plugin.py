"""Исключения внешнего SciPy не должны скрывать остановку или отказ evaluator."""
import importlib.util
import sys
from pathlib import Path

import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.errors import PlannerError
from mission_planner.scenarios.builtin import application_plugin


@pytest.fixture
def module():
    name = 'scipy_plugin_contract_test'
    spec = importlib.util.spec_from_file_location(name, Path('tutorials/optimization/07_external_optimizer.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        del sys.modules[name]


def test_mid_scipy_cancellation_retains_planner_error_and_does_not_evaluate(module, tmp_path, monkeypatch):
    intent, variables = module.example_intent()
    project = MissionProject(name='cancel-external-search')
    project.add_item(intent)
    calls = []
    entered = []
    original = module.differential_evolution
    def solve(*args, **kwargs):
        entered.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(module, 'differential_evolution', solve)
    def control():
        calls.append(bool(entered))
        if entered:
            raise PlannerError('COMPUTE_CANCELLED', 'Отмена во время работы внешнего алгоритма')
    planner = MissionPlanner(project, plugins=(application_plugin(), module.application_plugin()),
                             control=control, run_directory=tmp_path)
    response = planner.optimize(intent, variables=variables, parameters={'maxiter': 0}, raise_on_error=False)
    assert not response.ok and response.error_type == 'PlannerError'
    assert response.error.startswith('COMPUTE_CANCELLED:')
    assert entered == [True] and calls[-1] is True
    assert 'evaluate' not in planner.metrics.snapshot()
    assert len(project.get_items()) == 1


def test_external_library_does_not_relabel_a_physical_evaluation_error(module, tmp_path):
    intent, variables = module.example_intent()
    original = PlannerError('PHYSICAL_INPUT_UNAVAILABLE', 'Контроль переноса ошибки evaluator')
    def unavailable(_):
        raise original
    with pytest.raises(PlannerError) as captured:
        module.ScipyPlanOptimizer().optimize(intent, variables, unavailable, tmp_path, maxiter=0)
    assert captured.value is original


def test_single_objective_adapter_does_not_invent_multiobjective_weights(module, tmp_path):
    intent, variables = module.example_intent()
    intent.scenario.config['objectives'].append({
        'name': 'second', 'source': 'planning', 'metric': 'scheduled_time_s', 'direction': 'min', 'unit': 's'})
    def forbidden(_):
        pytest.fail('Несовместимый запрос должен быть отклонён до физики')
    with pytest.raises(PlannerError, match='OPTIMIZER_OBJECTIVE_UNSUPPORTED'):
        module.ScipyPlanOptimizer().optimize(intent, variables, forbidden, tmp_path)
