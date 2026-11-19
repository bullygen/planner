"""Настоящий внешний MuJoCo: данные, причинность и связь с общей операцией L2."""
import importlib.util
import sys
from pathlib import Path

import pytest

mujoco = pytest.importorskip('mujoco', reason='Требуется отдельный mujoco-core для проверки внешнего L3')

from planner import MissionPlanner
from planner.domain import Goals, MissionProject, ScheduleCandidate
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.builtin import application_plugin


@pytest.fixture
def module():
    name = 'mujoco_adapter_contract_test'
    spec = importlib.util.spec_from_file_location(name, Path('tutorials/mechanics/01_mujoco_example.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        del sys.modules[name]


def planner_for(module, intent):
    project = MissionProject(name='native-mechanism-check')
    project.add_item(intent)
    return MissionPlanner(project, plugins=(application_plugin(), module.application_plugin()))


def test_zero_worker_budget_stops_before_native_model_creation(module, monkeypatch, tmp_path):
    from aps_app.jobs.compute_budget import RuntimeBudget
    from planner.ports.runtime_budget import budget_scope
    intent = module.example_intent()
    plan = check_schedule(ScheduleCandidate(name='budget-check', scenario=intent.scenario,
                                           goals=Goals(name='none'), actions=[]))
    class ForbiddenModel:
        @staticmethod
        def from_xml_string(_):
            pytest.fail('При нулевом бюджете native-модель не создаётся')
    monkeypatch.setattr(mujoco, 'MjModel', ForbiddenModel)
    twin = module.MujocoTwin()
    budget = RuntimeBudget(tmp_path, {'simulator_calls': 0, 'wall_time_s': 10})
    with budget_scope(budget), pytest.raises(PlannerError, match='COMPUTE_BUDGET_EXHAUSTED'):
        twin.simulate_nominal(plan)
    assert twin.native_runs == budget.calls == 0


def test_shared_budget_counts_prefixes_and_final_execution(module, tmp_path):
    from aps_app.jobs.compute_budget import RuntimeBudget
    from planner.ports.runtime_budget import budget_scope
    intent = module.example_intent()
    planner = planner_for(module, intent)
    budget = RuntimeBudget(tmp_path, {'simulator_calls': 10, 'wall_time_s': 20})
    with budget_scope(budget):
        result = planner.evaluate(intent)
    assert result.feasible
    prefixes = result.schedule.diagnostics['external_dynamics']['native_prefix_evaluations']
    assert budget.calls == planner.registry.get('twin', 'example-mujoco').native_runs == prefixes + 2
