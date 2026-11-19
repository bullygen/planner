"""Восстановление одной цели: аналитические оси, до восьми слотов GDS, GLS 3×3.

Наблюдения — явная линейная fixture, не задержки реальной сети. Нет каталогов,
нагрузки, обучения или многосуточных расчётов.
"""

import pytest

from planner.domain import EngineSpec, SyntheticDataset
from planner.domain.plans import schedule_hash
from planner.plugins.twin.antenna.antenna_recovery import assess_antenna_recovery
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
from planner.plugins.twin.antenna.antennaarray import AntennaTwin

from tests.app.antenna.test_antenna_state import checked_plan
from tests.app.antenna.test_antenna_events import outage


class LinearObservation:
    """Три независимых уравнения y=I θ+noise с заданной covariance 1 или 4."""
    spec = EngineSpec(name='linear-fixture', kind='observation', plugin_id='linear-fixture',
                      plugin_version='1', implementation_digest='test', scenarios=['antennaarray'])

    def generate(self, execution, seed):
        import numpy as np
        scans = [a for a in execution.executed_actions if a.kind == 'science_scan']
        assert len(scans) == 1
        variance = 4. if 'antenna_execution' in execution.schedule.scenario.config else 1.
        return SyntheticDataset(name='linear-data', scenario=execution.schedule.scenario,
            schedule_hash=schedule_hash(execution.schedule), fidelity='analytic-test-fixture',
            records=[{'scan_id': scans[0].name, 'scan_end_s': scans[0].get_end_s()} for _ in range(3)],
            arrays={'design': np.eye(3).tolist(), 'covariance': (variance*np.eye(3)).tolist(),
                    'residual': [0., 0., 0.], 'truth_scaled': [0., 0., 0.],
                    'parameter_names': ['xp', 'yp', 'ut1'], 'parameter_scales': [1e-9, 1e-9, 1e-4]})


class Registry:
    def __init__(self):
        self.engines = {'scheduler': GdsScheduler(), 'twin': AntennaTwin(),
                        'observation': LinearObservation(), 'science': FisherScienceEngine()}

    def resolve(self, kind, scenario):
        return self.engines[kind]

    def application_plugins(self):
        from planner.plugins.builtin import application_plugin
        return (application_plugin(),)


def fixture(monkeypatch):
    import planner.plugins.scheduler.antenna.antenna_callbacks as callbacks
    monkeypatch.setattr(callbacks, 'visibility', lambda *args, **kwargs: {'visible': True})
    plan = checked_plan(monkeypatch)
    plan.scenario.config.update(science={}, gds={'iterations': 30, 'restarts': 1, 'repair_steps': 20})
    plan.scenario.profile.observation = 'linear-fixture'
    plan.scenario.profile.science = 'fisher'
    return check_schedule(plan, dynamics=True), Registry()


def configuration():
    return {'mode': 'antenna_recovery', 'seed': 3,
            'science_requirements': [{'metric': 'sigma_ut1_s', 'relation': 'max', 'threshold': .25, 'unit': 'ms'}],
            'cases': [{'name': 'observation-outage', 'probability': 1., 'event': outage(), 'window_s': [12., 20.]}]}


def test_cancellation_reaches_caller_and_does_not_become_fault_probability(monkeypatch):
    from aps_app.jobs.run_controller import JobInterrupted
    plan, registry = fixture(monkeypatch)
    calls = []
    def stop():
        calls.append(1)
        if len(calls) == 5:
            raise JobInterrupted('CANCELLED')
    with pytest.raises(JobInterrupted): assess_antenna_recovery(plan, registry, configuration(), control=stop)
