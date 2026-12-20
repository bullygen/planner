"""Условные covariance: 2×2 матрицы и граница native JSON, без SOAP rollout."""

from copy import deepcopy

import numpy as np
import pytest

from planner.runtime.fidelity import assess_fidelity, validate_assessment
from planner.runtime.registry import default_registry
from planner.domain import Action, ScheduleCandidate
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.twin.failures.parameter_sampling import prepare_sampling
from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from planner.plugins.twin.spacecraft.faults.failures import apply_failures
from planner.plugins.twin.spacecraft.faults.parameter_failures import KIND
from planner.plugins.twin.uncertainty import assess_ensemble
from tests.fixtures.spacecraft import demo_intent
from tests.planner.runtime.test_science_degradation import fixture as laboratory
from tests.planner.runtime.test_science_degradation import LaboratoryFaults


def craft():
    intent = demo_intent(exposure_s=2., scan_count=1)
    goal = intent.goals.get_items()[0]
    plan = check_schedule(ScheduleCandidate(name='parameter-contract', snapshot=intent.snapshot,
        goals=intent.goals, actions=[Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id,
            kind=goal.kind, resources=goal.resources, parameters=goal.parameters, start_s=2., duration_s=2.)]))
    body = plan.snapshot.config['soap_payload']['spacecraft']
    fault = {'type': KIND, 'parameters': [
        {'path': ['soap_payload', 'spacecraft', 'mass'], 'mean': (body['mass']+5.)*1000., 'unit': 'g'},
        {'path': ['soap_payload', 'spacecraft', 'inertia_tensor', 0], 'mean': body['inertia_tensor'][0]+1., 'unit': 'kg m2'}],
        'parameter_covariance': [[1e6, 2e3], [2e3, 4.]]}
    config = {'seed': 31, 'samples_per_stratum': 2,
        'fault_strata': [{'name': 'nominal', 'probability': .8},
                         {'name': 'mechanical', 'probability': .2, 'failures': [fault]}]}
    return plan, default_registry(), config


def test_physical_covariance_units_and_nominal_scope_are_preserved():
    plan, registry, config = craft(); original = deepcopy(config)
    base, plans = prepare_sampling(config, plan.snapshot, registry, schedule=plan)
    assert base == ([], None, []) and not plans[0]['conditional']
    parameters, covariance, transforms = plans[1]['prepared']
    np.testing.assert_allclose(covariance, [[1., 2.], [2., 4.]])
    assert parameters[0]['mean'] == pytest.approx(config['fault_strata'][1]['failures'][0]['parameters'][0]['mean']/1000.)
    assert transforms[0]['scale'] == .001 and not plans[1]['failures']
    assert config == original


def test_samples_reach_real_soap_json_boundary_and_are_not_repeated_or_clipped():
    plan, registry, config = craft(); before = plan.to_dict(); payloads = []

    class InputBoundary:
        def run_sequence(self, payload, sequence, **options):
            payloads.append(deepcopy(payload))
            # Проверяется именно переданный input реального SoapTwin, а не
            # физический результат: native процесс в этой fixture не запускается.
            raise PlannerError('FIXTURE_NATIVE_BOUNDARY', 'Остановлено на входе native')

    registry.engines[('twin', 'soap')] = SoapTwin(simulator=InputBoundary())
    result = assess_ensemble(plan, registry, config)
    assert len(payloads) == 4
    body = before['snapshot']['config']['soap_payload']['spacecraft']
    assert all(p['spacecraft'] == body for p in payloads[:2])
    for payload, row in zip(payloads[2:], result['samples'][2:], strict=True):
        values = [c['value'] for c in row['changes']]
        assert payload['spacecraft']['mass'] == values[0]
        assert payload['spacecraft']['inertia_tensor'][0] == values[1]
        assert values[1]-(body['inertia_tensor'][0]+1.) == pytest.approx(2.*(values[0]-(body['mass']+5.)))
        assert row['failure_modes'] == ['0000_EXTERNAL_ERROR']
        assert row['failures'] == []
        assert row['failure_configuration_ref']['stratum'] == 'mechanical'
    assert plan.to_dict() == before
    assert result['sampling_protocol']['scheme'] == 'stratified_conditional_gaussian_units_v1'


@pytest.mark.parametrize('change,code', [
    ({'parameter_covariance': [[1., 2.], [2., 1.]]}, '0235_COVARIANCE_INVALID'),
    ({'parameters': []}, '0235_COVARIANCE_INVALID'),
    ({'extra': 1}, '1226_SOAP_PARAMETER_FAULT_INVALID'),
])
def test_bad_covariance_is_rejected_before_native(change, code):
    plan, registry, config = craft()
    config['fault_strata'][1]['failures'][0].update(change)
    with pytest.raises(PlannerError, match=code):
        validate_assessment(plan.snapshot, registry, {'configuration': config})
    assert registry.resolve('twin', plan.snapshot)._simulator is None


@pytest.mark.parametrize('path,unit,code', [
    (['soap_payload', 'simulation', 'step'], 's', '1226_SOAP_PARAMETER_FAULT_INVALID'),
    (['soap_payload', 'spacecraft', 'state_vector', 0], 'km', '1226_SOAP_PARAMETER_FAULT_INVALID'),
    (['soap_payload', 'spacecraft', 'mass'], 's', '1607_UNIT_INCOMPATIBLE'),
    (['soap_payload', 'control_systems', 'reaction_wheels', 'parameters', 0, 'acc_speed'], 'rad/s2', 'PARAMETER_'),
])
def test_nonphysical_or_unconfirmed_input_is_rejected_before_f1(path, unit, code):
    plan, registry, config = craft()
    config['fault_strata'][1]['failures'][0]['parameters'][0].update(path=path, unit=unit)
    del config['samples_per_stratum']
    with pytest.raises(PlannerError, match=code):
        assess_fidelity(plan, registry, config, {'stages': [{'tier': 'F2', 'samples_per_stratum': 1}]})
    assert registry.resolve('twin', plan.snapshot)._simulator is None


def test_distribution_cannot_be_silently_applied_as_mean_or_rewrite_past():
    plan, registry, config = craft(); before = plan.to_dict()
    failures = config['fault_strata'][1]['failures']
    with pytest.raises(PlannerError, match='FAULT_REALIZATION_REQUIRED'):
        apply_failures(plan, failures)
    assert plan.to_dict() == before
    config['fault_strata'][1]['failures'] *= 2
    with pytest.raises(PlannerError, match='SOAP_PARAMETER_FAULT_INVALID'):
        prepare_sampling(config, plan.snapshot, registry)
    config['fault_strata'][1]['failures'] = failures[:1]
    plan.snapshot.config['past_until_s'] = 1.
    with pytest.raises(PlannerError, match='SOAP_PARAMETER_FAULT_INVALID'):
        prepare_sampling(config, plan.snapshot, registry)


def conditional_laboratory():
    plan, registry = laboratory()

    class ConditionalModel(LaboratoryFaults):
        @staticmethod
        def validate_named_failures(snapshot, registry, configuration, **options):
            for stratum in configuration['fault_strata']:
                if any(fault['type'] != 'lab_distribution' for fault in stratum.get('failures', [])):
                    raise PlannerError('LAB_FAULT_INVALID', 'Неизвестная модель')

        @staticmethod
        def sampling_override(snapshot, stratum):
            event = stratum['failures'][0]
            return {'distribution': {key: event[key] for key in ('parameters', 'parameter_covariance')}, 'failures': []}

    twin = registry.resolve('twin', plan.snapshot)
    twin.failure_model = lambda: ConditionalModel
    twin.configuration_unit = lambda path, scene: 's' if path == ['offset_s'] else None
    config = {'seed': 53, 'samples_per_stratum': 2, 'cvar_alpha': .75,
        'science_degradation': [{'name': 'delay', 'metric': 'duration', 'direction': 'min', 'unit': 'ms'}],
        'parameters': [{'path': ['offset_s'], 'mean': .5, 'unit': 's'}], 'parameter_covariance': [[0.]],
        'fault_strata': [{'name': 'base', 'probability': .75}, {'name': 'conditional', 'probability': .25,
            'failures': [{'type': 'lab_distribution', 'parameters': [{'path': ['offset_s'], 'mean': 2000., 'unit': 'ms'}],
                          'parameter_covariance': [[0.]]}]}]}
    return plan, registry, config


def test_unknown_instrument_replaces_complete_distribution_and_preserves_paired_science_and_cache():
    plan, registry, config = conditional_laboratory(); cache = {}
    result = assess_ensemble(plan, registry, config, _sample_cache=cache)
    assert result['science_loss.delay.mean'] == pytest.approx(875.)
    assert result['science_loss.delay.cvar'] == pytest.approx(2000.)
    assert [r['changes'][0]['value'] for r in result['samples']] == [.5, .5, 2., 2.]
    twin = registry.resolve('twin', plan.snapshot)
    assert len(twin.calls) == 8  # Каждому варианту парный исходный план.
    larger = assess_ensemble(plan, registry, config | {'samples_per_stratum': 3}, _sample_cache=cache)
    assert larger['new_runs'] == 2 and len(twin.calls) == 12
    assert larger['science_loss.delay.mean'] == pytest.approx(875.)
    # Изменение условной модели не может переиспользовать прежние draws.
    config['fault_strata'][1]['failures'][0]['parameters'][0]['mean'] = 3000.
    changed = assess_ensemble(plan, registry, config, _sample_cache=cache)
    assert changed['new_runs'] == 4 and changed['science_loss.delay.mean'] == pytest.approx(1125.)


def test_ground_axis_fields_participate_in_spacecraft_cache_identity(tmp_path, monkeypatch):
    from pathlib import Path
    from planner.plugins.twin.antenna import antenna_units

    before = SoapTwin().spec.implementation_digest
    copy = tmp_path / 'antenna_units.py'
    copy.write_bytes(Path(antenna_units.__file__).read_bytes())
    monkeypatch.setitem(SoapTwin.IMPLEMENTATION_FILES, 'antenna_drive_fields', copy)
    assert SoapTwin().spec.implementation_digest == before
    copy.write_text("AXIS_UNITS = {'az_deg': 'deg'}")
    assert SoapTwin().spec.implementation_digest != before


def test_sparse_sample_cache_preserves_independent_draws_and_reference_seeds():
    plan, registry, config = conditional_laboratory()
    config['parameter_covariance'] = [[0.01]]
    config['fault_strata'][1]['failures'][0]['parameter_covariance'] = [[10000.]]
    cache = {}
    first = assess_ensemble(plan, registry, config, _sample_cache=cache)
    assert first['new_runs'] == len(cache) == 4
    first['samples'][0]['changes'][0]['value'] = -1.  # Не менять сохранённое значение.
    del cache[next(key for key in cache if key[1:] == (0, 1))]
    larger = config | {'samples_per_stratum': 3}
    mixed = assess_ensemble(plan, registry, larger, _sample_cache=cache)
    fresh = assess_ensemble(plan, registry, larger)
    assert mixed['new_runs'] == 3 and fresh['new_runs'] == 6
    assert mixed['samples'] == fresh['samples']
    assert all(row['seed'] == row['reference_seed'] for row in mixed['samples'])


def test_failed_conditional_draw_keeps_weight_and_is_not_resampled():
    plan, registry, config = conditional_laboratory()
    config['fault_strata'][1]['failures'][0]['parameters'][0]['mean'] = 99000.
    result = assess_ensemble(plan, registry, config)
    assert [row['changes'][0]['value'] for row in result['samples']] == [.5, .5, 99., 99.]
    assert result['success_probability'] == .75
    assert result['science_degradation']['delay']['unavailable_probability_mass'] == .25
    assert result['science_loss.delay.mean'] is None
    assert len(registry.resolve('twin', plan.snapshot).calls) == 8


@pytest.mark.parametrize('override', [{}, {'distribution': {}, 'failures': []},
    {'distribution': {'parameters': [], 'parameter_covariance': []}, 'failures': []}])
def test_invalid_sampling_hook_fails_before_any_twin_call(override):
    plan, registry, config = conditional_laboratory()
    model = registry.resolve('twin', plan.snapshot).failure_model()
    model.sampling_override = staticmethod(lambda scene, stratum: override)
    with pytest.raises(PlannerError, match='FAULT_MODEL_CONTRACT_INVALID'):
        assess_ensemble(plan, registry, config)
    assert registry.resolve('twin', plan.snapshot).calls == []
