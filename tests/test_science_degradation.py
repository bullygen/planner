"""Общий ансамбль для придуманного прибора: одна операция, скаляры, без SOAP/GDS."""

from types import SimpleNamespace as NS

import pytest

from mission_planner.app.fidelity import assess_fidelity, validate_assessment
from mission_planner.app.registry import EngineRegistry, engine_spec
from mission_planner.domain import (Action, DynamicConstraintFeedback, EngineProfile, Goals, ObservationGoal,
    ScenarioSnapshot, ScheduleCandidate, ScienceEvaluation, SyntheticDataset, TwinRunResult)
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.twin.fault_dispatch import selected_model, validate_faults
from mission_planner.plugins.twin.uncertainty import assess_ensemble, fault_variant
from mission_planner.plugins.science.degradation import validate_comparisons


class LaboratoryFaults:
    """Только тестовый вход прибора; общему APS неизвестны параметры этого отказа."""
    @staticmethod
    def failure_catalogue():
        return {'schema': 'laboratory-faults-1', 'models': [{'type': 'detector_offset'}]}

    @staticmethod
    def validate_named_failures(scenario, registry, configuration, *, schedule=None):
        for stratum in configuration.get('fault_strata', []):
            for fault in stratum.get('failures', []):
                if fault != {'type': 'detector_offset', 'offset_s': 2.}:
                    raise PlannerError('LAB_FAULT_INVALID', 'Неизвестное воздействие')

    @staticmethod
    def apply_failures(schedule, failures):
        for fault in failures:
            schedule.scenario.config['offset_s'] = fault['offset_s']


class LaboratoryTwin:
    SCENARIOS = ('laboratory',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'twin', 'lab')
        self.calls = []

    def failure_model(self):
        return LaboratoryFaults

    def simulate_nominal(self, schedule, seed=42):
        self.calls.append((schedule.scenario.config['offset_s'], seed))
        if schedule.scenario.config['offset_s'] == 99.:
            raise PlannerError('LAB_FAILED', 'Нет измерения')
        return TwinRunResult(name='run', schedule=schedule.clone(), success=True,
            executed_actions=[a.clone() for a in schedule.actions], feedback=DynamicConstraintFeedback(name='feedback'))


class LaboratoryObserver:
    SCENARIOS = ('laboratory',)
    def __init__(self):
        self.spec = engine_spec(type(self), 'observation', 'lab')

    def exposure_actions(self, schedule):
        return [a.name for a in schedule.actions]

    def generate(self, execution, seed=42):
        from mission_planner.domain.plans import schedule_hash
        return SyntheticDataset(name='measurement', scenario=execution.schedule.scenario.clone(),
            schedule_hash=schedule_hash(execution.schedule), arrays={
            'duration': 10. + execution.schedule.scenario.config['offset_s'] + (seed % 17) / 100.})


class LaboratoryScience:
    SCENARIOS = ('laboratory',)
    def __init__(self):
        self.spec = engine_spec(type(self), 'science', 'lab')

    def infer(self, dataset):
        from mission_planner.plugins.science.label_sources import declare
        return declare(ScienceEvaluation(name='science', metrics={'duration': dataset.arrays['duration']},
                                 metric_units={'duration': 's'}), dataset,
                       producer='laboratory.literal_duration', kind='fast_estimate')


def fixture():
    """Расширение не регистрирует MSB entity/operation и не редактирует domain."""
    scene = ScenarioSnapshot(name='lab', scenario='laboratory', epoch_utc='2026-01-01T00:00:00Z', frame='ICRF',
        horizon_s=10., time_quantum_s=1., config={'offset_s': 0.},
        profile=EngineProfile(name='lab', twin='lab', observation='lab', science='lab'))
    goals = Goals(name='goals')
    goals.add(ObservationGoal(name='measurement', kind='measure', duration_s=1., target_id='sample'))
    plan = check_schedule(ScheduleCandidate(name='plan', scenario=scene, goals=goals, actions=[
        Action(name='measurement', goal_id='measurement', kind='measure', duration_s=1., start_s=0., target_id='sample')]))
    assert plan.status == 'FEASIBLE'
    registry = EngineRegistry(plugins=())
    for engine in (LaboratoryTwin(), LaboratoryObserver(), LaboratoryScience()):
        registry.register(engine)
    return plan, registry


def configuration():
    return {'seed': 53, 'samples_per_stratum': 1, 'cvar_alpha': .75,
        'science_degradation': [{'name': 'delay', 'metric': 'duration', 'direction': 'min', 'unit': 'ms'}],
        'fault_strata': [{'name': 'nominal', 'probability': .75}, {'name': 'offset', 'probability': .25,
            'failures': [{'type': 'detector_offset', 'offset_s': 2.}]}]}


def test_unknown_instrument_dispatch_and_paired_units_weighted_tail_and_l1():
    from mission_planner.operations.workflow import objective_values
    plan, registry = fixture()
    before = plan.to_dict()
    validate_faults(plan.scenario, registry, configuration(), schedule=plan)
    validate_assessment(plan.scenario, registry, {'configuration': configuration()})
    result = assess_ensemble(plan, registry, configuration())
    assert result['failure_model_registry']['schema'] == 'laboratory-faults-1'
    assert result['n_runs'] == 2 and result['twin_calls'] == 3 and result['reference_twin_calls'] == 1
    assert result['science_loss.delay.mean'] == pytest.approx(500.)
    assert result['science_loss.delay.cvar'] == pytest.approx(2000.)
    assert result['metric_units']['science_loss.delay.cvar'] == 'ms'
    assert result['cvar_exposure_loss'] == 0.  # Исполнение полностью, но научная метрика хуже.
    assert result['science_degradation']['delay']['available_probability_mass'] == 1.
    calls = registry.resolve('twin', plan.scenario).calls
    assert calls[1][1] == calls[2][1]  # Шум пары общий, его разность в loss равна нулю.
    assert plan.to_dict() == before
    plan.scenario.config['objectives'] = [{'name': 'robust_science', 'source': 'robustness',
        'metric': 'science_loss.delay.cvar', 'direction': 'min', 'unit': 's'}]
    assert objective_values(plan, None, None, result) == {'robust_science': pytest.approx(2.)}


def test_missing_science_does_not_turn_into_zero_or_conditioned_l1_objective():
    plan, registry = fixture()
    config = configuration()
    config['fault_strata'][1] = {'name': 'unmeasured', 'probability': .25,
        'changes': [{'path': ['offset_s'], 'value': 99.}]}
    result = assess_ensemble(plan, registry, config)
    assert result['science_loss.delay.mean'] is result['science_loss.delay.cvar'] is None
    assert result['science_degradation']['delay']['unavailable_probability_mass'] == .25
    assert result['science_degradation']['delay']['conditional_mean_signed_loss'] == 0.
    assert result['samples'][1]['science_degradation']['delay']['reference'] is not None
    assert result['samples'][1]['science_degradation']['delay']['realized'] is None


def test_direction_max_keeps_improvement_negative_and_zero_weight_missing_does_not_poison_result():
    plan, registry = fixture()
    config = configuration()
    config['science_degradation'][0]['direction'] = 'max'
    config['fault_strata'].append({'name': 'impossible', 'probability': 0.,
        'changes': [{'path': ['offset_s'], 'value': 99.}]})
    result = assess_ensemble(plan, registry, config)
    assert result['science_loss.delay.mean'] == pytest.approx(-500.)
    assert result['science_loss.delay.cvar'] == 0.
    assert result['science_degradation']['delay']['complete']


def test_adaptive_cache_reuses_both_members_of_pair():
    plan, registry = fixture()
    config = configuration(); del config['samples_per_stratum']
    base_resolve = registry.resolve
    registry.resolve = lambda kind, scene: NS(check=lambda plan, **kw: check_schedule(plan)) if kind == 'scheduler' else base_resolve(kind, scene)
    result = assess_fidelity(plan, registry, config, {'stages': [
        {'tier': 'F2', 'samples_per_stratum': 1}, {'tier': 'F3', 'samples_per_stratum': 2}]})
    assert result['n_runs'] == 4 and result['reference_twin_calls'] == 2
    assert result['twin_calls'] == len(registry.resolve('twin', plan.scenario).calls) == 7  # F1 + 4 + 2
    assert [s['new_runs'] for s in result['fidelity_history']] == [2, 2]


def test_msb_assess_keeps_comparisons_and_paired_seeds_in_serialized_result():
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import MissionProject
    plan, registry = fixture()
    project = MissionProject(name='lab'); project.add_item(plan)
    planner = MissionPlanner(project, registry=registry)
    result = planner.assess(project.get_item(plan.name), configuration=configuration())
    assert result.summary['science_loss.delay.cvar'] == pytest.approx(2000.)
    restored = type(result).from_dict(result.to_dict())
    assert restored.summary == result.summary
    assert restored.samples[1]['reference_seed'] == result.samples[1]['reference_seed']
    assert restored.samples[1]['science_degradation']['delay']['unit'] == 'ms'
    assert 'science_degradation' not in planner.describe_operations()


def test_bad_units_and_bad_faults_are_protocol_errors_before_f1():
    plan, registry = fixture()
    config = configuration()
    config['science_degradation'][0]['unit'] = 'kg'
    with pytest.raises(PlannerError, match='UNIT_INCOMPATIBLE'):
        assess_ensemble(plan, registry, config)
    config = configuration(); del config['samples_per_stratum']
    config['fault_strata'][1]['failures'][0]['type'] = 'typo'
    registry.resolve('twin', plan.scenario).calls.clear()
    with pytest.raises(PlannerError, match='LAB_FAULT_INVALID'):
        validate_assessment(plan.scenario, registry, {'configuration': config | {'samples_per_stratum': 1}})
    with pytest.raises(PlannerError, match='LAB_FAULT_INVALID'):
        assess_fidelity(plan, registry, config, {'stages': [{'tier': 'F2', 'samples_per_stratum': 1}]})
    assert registry.resolve('twin', plan.scenario).calls == []


def test_optional_fault_contract_and_no_implicit_default_registry():
    plan, registry = fixture()
    faults = configuration()['fault_strata'][1]['failures']
    variant = fault_variant(plan, [], failures=faults, registry=registry)
    assert variant.scenario.config['offset_s'] == 2. and plan.scenario.config['offset_s'] == 0.
    twin = registry.resolve('twin', plan.scenario)
    twin.failure_model = None
    validate_faults(plan.scenario, registry, {'fault_strata': []})
    with pytest.raises(PlannerError, match='FAULT_MODEL_NOT_AVAILABLE'):
        selected_model(plan.scenario, registry)
    twin.failure_model = lambda: NS()
    with pytest.raises(PlannerError, match='FAULT_MODEL_CONTRACT_INVALID'):
        selected_model(plan.scenario, registry)


def test_fault_payloads_are_released_before_reference_and_reference_failure_is_unknown():
    """Проверка времени жизни объектов без больших массивов и нагрузочного теста."""
    import weakref
    plan, registry = fixture()
    config = configuration(); config['fault_strata'] = [config['fault_strata'][1] | {'probability': 1.}]
    twin, observer = registry.resolve('twin', plan.scenario), registry.resolve('observation', plan.scenario)
    simulate, generate, references = twin.simulate_nominal, observer.generate, []
    def observed(execution, **kwargs):
        data = generate(execution, **kwargs)
        if execution.schedule.scenario.config['offset_s']:
            references.extend([weakref.ref(execution), weakref.ref(data)])
        return data
    def nominal_check(schedule, **kwargs):
        if not schedule.scenario.config['offset_s']:
            assert references and all(ref() is None for ref in references)
            result = simulate(schedule, **kwargs)
            result.success = False
            return result
        return simulate(schedule, **kwargs)
    observer.generate, twin.simulate_nominal = observed, nominal_check
    result = assess_ensemble(plan, registry, config)
    assert result['science_loss.delay.mean'] is None
    assert result['samples'][0]['execution_success']
    assert result['samples'][0]['reference_execution_success'] is False
    assert 'SCIENCE_REFERENCE_UNCONFIRMED' in result['samples'][0]['reference_error']


@pytest.mark.parametrize('phase', ['fault', 'reference'])
def test_compute_cancellation_is_not_counted_as_a_scientific_failure(phase):
    plan, registry = fixture()
    config = configuration(); config['fault_strata'] = [config['fault_strata'][1] | {'probability': 1.}]
    twin = registry.resolve('twin', plan.scenario); simulate = twin.simulate_nominal
    def cancelled(schedule, **kwargs):
        if bool(schedule.scenario.config['offset_s']) == (phase == 'fault'):
            raise PlannerError('COMPUTE_BUDGET_EXHAUSTED', 'Исчерпан бюджет')
        return simulate(schedule, **kwargs)
    twin.simulate_nominal = cancelled
    with pytest.raises(PlannerError, match='COMPUTE_BUDGET_EXHAUSTED'):
        assess_ensemble(plan, registry, config)


@pytest.mark.parametrize('specs', [None, {}, [{}], [dict(name='x', metric='duration', direction='unknown', unit='s')],
    [dict(name='x', metric='duration', direction='max', unit='s')]*2])
def test_invalid_comparison_configuration(specs):
    with pytest.raises(PlannerError, match='SCIENCE_DEGRADATION_INVALID'):
        validate_comparisons({'science_degradation': specs})
