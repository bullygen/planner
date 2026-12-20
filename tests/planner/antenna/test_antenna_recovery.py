"""Восстановление одной цели: аналитические оси, до восьми слотов GDS, GLS 3×3.

Наблюдения — явная линейная fixture, не задержки реальной сети. Нет каталогов,
нагрузки, обучения или многосуточных расчётов.
"""

from copy import deepcopy
import math

import pytest

from planner.domain import EngineSpec, MissionProject, SyntheticDataset
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.twin.antenna.antenna_recovery import assess_antenna_recovery
from planner.plugins.twin.antenna.antenna_recovery import validate_configuration
from planner.plugins.twin.antenna.antenna_recovery_metrics import science_comparison
from planner.plugins.twin.antenna.antenna_recovery_metrics import science_summary
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
from planner.plugins.twin.antenna.antennaarray import AntennaTwin

from tests.fixtures.antenna import checked_plan, outage


class LinearObservation:
    """Три независимых уравнения y=I θ+noise с заданной covariance 1 или 4."""
    spec = EngineSpec(name='linear-fixture', kind='observation',
                      plugin_version='1', implementation_digest='test', domains=['antennaarray'])

    def generate(self, execution, seed):
        import numpy as np
        scans = [a for a in execution.executed_actions if a.kind == 'science_scan']
        assert len(scans) == 1
        variance = 4. if 'antenna_execution' in execution.schedule.snapshot.config else 1.
        return SyntheticDataset(name='linear-data', snapshot=execution.schedule.snapshot,
            schedule_hash=schedule_hash(execution.schedule), fidelity='analytic-test-fixture',
            records=[{'scan_id': scans[0].name, 'scan_end_s': scans[0].get_end_s()} for _ in range(3)],
            arrays={'design': np.eye(3).tolist(), 'covariance': (variance*np.eye(3)).tolist(),
                    'residual': [0., 0., 0.], 'truth_scaled': [0., 0., 0.],
                    'parameter_names': ['xp', 'yp', 'ut1'], 'parameter_scales': [1e-9, 1e-9, 1e-4]})


class Registry:
    def __init__(self):
        self.engines = {'scheduler': GdsScheduler(), 'twin': AntennaTwin(),
                        'observation': LinearObservation(), 'science': FisherScienceEngine()}

    def resolve(self, kind, snapshot):
        return self.engines[kind]

    def application_plugins(self):
        from planner.plugins.builtin import application_plugin
        return (application_plugin(),)


def fixture(monkeypatch):
    import planner.plugins.scheduler.antenna.tracking.callbacks as callbacks
    monkeypatch.setattr(callbacks, 'visibility', lambda *args, **kwargs: {'visible': True})
    plan = checked_plan(monkeypatch)
    plan.snapshot.config.update(science={}, gds={'iterations': 30, 'restarts': 1, 'repair_steps': 20})
    plan.snapshot.profile.observation = 'linear-fixture'
    plan.snapshot.profile.science = 'fisher'
    return check_schedule(plan, dynamics=True), Registry()


def configuration():
    return {'mode': 'antenna_recovery', 'seed': 3,
            'science_requirements': [{'metric': 'sigma_ut1_s', 'relation': 'max', 'threshold': .25, 'unit': 'ms'}],
            'cases': [{'name': 'observation-outage', 'probability': 1., 'event': outage(), 'window_s': [12., 20.]}]}


def test_real_repair_and_linear_gls_preserve_input_and_report_actual_outcomes(monkeypatch):
    plan, registry = fixture(monkeypatch)
    before = deepcopy(plan.to_dict())
    progress = []
    result = assess_antenna_recovery(plan, registry, configuration(), progress=progress.append)
    assert result['confirmed_repair_probability'] == 1.
    assert result['quality_pass_probability_confirmed'] == 1. and result['quality_unknown_probability_mass'] == 0.
    # F меняется с I на I/4; det(F_after)/det(F_before)=1/4³, не отношение logdet.
    assert result['mean_science_retention'] == pytest.approx(1./64.)
    assert result['p05_science_retention'] == result['worst_case_science_retention'] == result['mean_science_retention']
    row = result['samples'][0]
    assert result['network_availability']['station_pool_count'] == 4  # Включая незапланированную idle станцию.
    assert result['network_availability']['minimum_stations_per_science_scan'] == 3
    assert result['structural_redundancy'] == 1
    assert row['network_availability']['structural_redundancy'] == 0
    assert row['network_availability']['interval_s'][0] == row['at_s']
    assert 'intervals' not in row['network_availability']
    assert row['changed_goal_count'] == 1 and row['scan_retention'] == row['baseline_retention'] == 1.
    assert row['control_recovery_s'] == pytest.approx(.1)
    assert row['time_to_first_science_s'] >= 4. and row['replanning_wall_s'] >= 0.
    assert row['sigma_ratios']['sigma_ut1_s'] == pytest.approx(2.)
    assert row['science']['successful_scans'] == 1 and row['science']['successful_baseline_delays'] == 3
    assert row['science']['max_observation_gap_s'] >= 13.
    assert 'observed_intervals_s' not in row['science'] and 'covariance' not in row['science']
    assert row['gds_counters']['compiled_problems'] == 1
    assert progress == [{'completed': 1, 'total': 1, 'case': 'observation-outage'}]
    assert plan.to_dict() == before


def test_unknown_recovery_science_is_not_reported_as_zero_retention(monkeypatch):
    plan, registry = fixture(monkeypatch)
    config = configuration()
    config['cases'] = [dict(config['cases'][0], probability=.75),
                       {'name': 'source-absent', 'probability': .25, 'window_s': [12., 20.],
                        'event': {'type': 'source_disable', 'source_ids': ['fixed'],
                                  'at_utc': '2026-10-09T00:00:11Z', 'end_utc': '2026-10-09T00:00:20Z'}}]
    result = assess_antenna_recovery(plan, registry, config)
    assert result['confirmed_repair_probability'] == .75
    assert result['mean_science_retention'] is None and result['worst_case_science_retention'] is None
    assert result['science_retention_known_probability_mass'] == .75
    assert result['quality_pass_probability_confirmed'] == .75 and result['quality_unknown_probability_mass'] == .25
    assert result['samples'][1]['science_retention'] is None and result['samples'][1]['science'] is None
    assert result['samples'][1]['repair_success'] is False


@pytest.mark.parametrize('field,value', [('seed', True), ('seed', -1), ('cases', []), ('extra', 1), ('mode', 'unknown')])
def test_configuration_rejected_before_nominal(monkeypatch, field, value):
    plan, registry = fixture(monkeypatch)
    config = configuration(); config[field] = value
    registry.engines['twin'].simulate_nominal = lambda *a, **kw: pytest.fail('Неверная конфигурация не должна запускать L3')
    with pytest.raises(PlannerError, match='0987_RECOVERY_CONFIGURATION_INVALID'): assess_antenna_recovery(plan, registry, config)


@pytest.mark.parametrize('field,value', [('probability', .5), ('probability', True), ('probability', float('nan')),
    ('release_future_locks', 'false'), ('window_s', [10., 20.]), ('goal_ids', ['scan', 'scan']), ('extra', 1)])
def test_invalid_case_is_not_silently_reweighted_or_ignored(monkeypatch, field, value):
    plan, registry = fixture(monkeypatch)
    config = configuration(); config['cases'][0][field] = value
    code = '0987_RECOVERY_CONFIGURATION_INVALID'
    with pytest.raises(PlannerError, match=code): validate_configuration(plan.snapshot, registry, config)


def test_actual_engine_requirements_and_adaptive_mode_are_explicit(monkeypatch):
    from planner.runtime.fidelity import validate_assessment
    plan, registry = fixture(monkeypatch)
    config = configuration()
    validate_assessment(plan.snapshot, registry, {'configuration': config})
    with pytest.raises(PlannerError, match='FIDELITY_POLICY_INVALID'):
        validate_assessment(plan.snapshot, registry, {'configuration': config, 'fidelity_policy': {}})
    registry.engines['scheduler'] = GdsScheduler(physical_checks=False)
    with pytest.raises(PlannerError, match='ENGINE_CAPABILITY_MISSING'): validate_configuration(plan.snapshot, registry, config)
    plan.snapshot.domain = 'spacecraft'
    with pytest.raises(PlannerError, match='ENGINE_DOMAIN_MISMATCH'): validate_configuration(plan.snapshot, registry, config)


def test_msb_assess_and_l1_objective_share_real_summary_and_units(monkeypatch, tmp_path):
    from planner import MissionPlanner
    from planner.operations.workflow import objective_values
    plan, registry = fixture(monkeypatch)
    project = MissionProject(name='recovery-contract'); project.add_item(plan)
    planner = MissionPlanner(project, run_directory=tmp_path)
    monkeypatch.setattr(planner.registry, 'resolve', registry.resolve)
    report = planner.assess(plan, configuration=configuration())
    from planner.domain import EnsembleResult
    assert isinstance(report, EnsembleResult)
    assert report.summary['confirmed_repair_probability'] == 1.
    plan.snapshot.config['objectives'] = [{'name': 'recovery', 'source': 'robustness', 'metric': 'confirmed_repair_probability', 'direction': 'max', 'unit': '%'}]
    assert objective_values(plan, None, None, report.summary) == {'recovery': 100.}


def test_shared_assessment_used_by_teacher_and_benchmark_dispatches_recovery(monkeypatch):
    """Проверяется общий dispatcher; обучение и генерация датасетов не запускаются."""
    from planner.runtime.fidelity import assess_configuration
    plan, registry = fixture(monkeypatch)
    report = assess_configuration(plan, registry, {'configuration': configuration()})
    assert report['confirmed_repair_probability'] == 1.
    assert report['mean_science_retention'] == pytest.approx(1/64)


def test_logdet_large_offset_and_missing_basis_are_handled_without_fake_values():
    nominal = {'metrics': {'fisher_logdet_scaled': 1000.}, 'identifiable': True, 'eop_names': ['xp','yp','ut1'],
               'scale_hash': 'same', 'successful_scans': 1, 'successful_baseline_delays': 3}
    actual = deepcopy(nominal); actual.update(time_to_first_science_s=5.)
    actual['metrics']['fisher_logdet_scaled'] = 1000.-math.log(8)
    assert science_comparison(nominal, actual, 0.)['science_retention'] == pytest.approx(1/8)
    actual['scale_hash'] = 'different'
    with pytest.raises(PlannerError, match='RECOVERY_INFORMATION_BASIS'): science_comparison(nominal, actual, 0.)
    actual['identifiable'] = False
    value = science_comparison(nominal, actual, 0.)
    assert value['science_retention'] is None and value['retention_status'] == 'unidentifiable'


def test_cancellation_reaches_caller_and_does_not_become_fault_probability(monkeypatch):
    from tests.planner.fixtures.control import ControlInterrupted as JobInterrupted
    plan, registry = fixture(monkeypatch)
    calls = []
    def stop():
        calls.append(1)
        if len(calls) == 5:
            raise JobInterrupted('CANCELLED')
    with pytest.raises(JobInterrupted, match='CANCELLED'): assess_antenna_recovery(plan, registry, configuration(), control=stop)


def test_exhausted_budget_after_repair_is_not_a_physical_outcome(monkeypatch, tmp_path):
    from planner.runtime.compute_budget import RuntimeBudget, resolve_limits
    plan, registry = fixture(monkeypatch)
    budget = RuntimeBudget(tmp_path, resolve_limits({'simulator_calls': 1}))
    observer = registry.engines['observation']
    generate = observer.generate

    def limited(*args, **kwargs):
        budget.consume_simulator_call()
        return generate(*args, **kwargs)

    monkeypatch.setattr(observer, 'generate', limited)
    with pytest.raises(PlannerError, match='0212_COMPUTE_BUDGET_EXHAUSTED'):
        assess_antenna_recovery(plan, registry, configuration())


def test_multiple_science_limits_convert_from_single_canonical_metric(monkeypatch):
    plan, registry = fixture(monkeypatch)
    execution = registry.resolve('twin', plan.snapshot).simulate_nominal(plan)
    data = registry.resolve('observation', plan.snapshot).generate(execution, seed=3)
    science = registry.resolve('science', plan.snapshot).infer(data)
    requirements = [{'metric':'sigma_ut1_s','relation':'min','threshold':.09,'unit':'ms'},
                    {'metric':'sigma_ut1_s','relation':'max','threshold':.00011,'unit':'s'}]
    summary = science_summary(execution, data, science, requirements)
    assert summary['quality_pass'] and summary['metric_units']['sigma_ut1_s'] == 's'
