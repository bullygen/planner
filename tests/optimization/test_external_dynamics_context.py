"""Неверный связующий контекст отклоняется до запуска внешней физики."""
from types import SimpleNamespace

import pytest
from application.test_external_twin_check import ContractTwin, schedule

from mission_planner.domain import ExperimentIntent
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler


@pytest.mark.parametrize('fields', [
    {'initial_state': []}, {'initial_state': [float('nan')]}, {'initial_state': [True]},
    {'resource_name': ''}, {'resource_name': 1}, {'install': None},
])
def test_invalid_context_fails_before_any_twin_call(fields):
    class Adapter:
        def prepare(self, *args, **kwargs):
            return SimpleNamespace(**({'initial_state': [0.0], 'resource_name': 'device',
                                       'install': lambda *args, **kwargs: None} | fields))
    plan, twin = schedule(), ContractTwin()
    intent = ExperimentIntent(name='context-check', scenario=plan.scenario, goals=plan.goals)
    solver = GdsScheduler(twin=twin, dynamics_adapter=Adapter(), scenarios=('external-device',))
    with pytest.raises(PlannerError, match='DYNAMICS_ADAPTER_INVALID'):
        solver.compile(intent)
    assert twin.calls == []


def test_unknown_domain_has_no_implicit_spacecraft_physics():
    plan, twin = schedule(), ContractTwin()
    intent = ExperimentIntent(name='unknown-physics', scenario=plan.scenario, goals=plan.goals)
    solver = GdsScheduler(twin=twin, scenarios=('external-device',))
    with pytest.raises(PlannerError, match='DYNAMICS_ADAPTER_REQUIRED'):
        solver.compile(intent)
    assert twin.calls == []
