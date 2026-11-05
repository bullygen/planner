"""Именованная энергетика КА: шесть секунд C++ баланса, без запуска SOAP."""

from copy import deepcopy

import pytest

from mission_planner.app.registry import EngineRegistry
from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import SUPPORTED
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import PENDING
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import apply_failures
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import compile_failures
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import failure_catalogue
from mission_planner.plugins.twin.spacecraft.spacecraft_failures import validate_named_failures
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from mission_planner.plugins.twin.fault_dispatch import selected_model
from mission_planner.scenarios.spacecraft.spacecraft_power import navigator_heritage_array
from spacecraft.test_spacecraft_resource_contracts import schedule


def fixture():
    plan = schedule()
    plan.scenario.profile.twin = 'soap'
    registry = EngineRegistry(plugins=())
    registry.register(SoapTwin())
    return plan, registry


def test_two_scenarios_select_model_without_starting_soap_or_claiming_pending_models():
    plan, registry = fixture()
    for scenario in ('spacecraft', 'svlbi'):
        plan.scenario.scenario = scenario
        assert selected_model(plan.scenario, registry).failure_catalogue() == failure_catalogue()
    assert set(registry.resolve('twin', plan.scenario).spec.capabilities['fault_models']) == set(SUPPORTED)
    assert registry.resolve('twin', plan.scenario)._simulator is None
    for kind in PENDING:
        with pytest.raises(PlannerError, match='FAULT_MODEL_NOT_AVAILABLE'):
            compile_failures(plan.scenario, [{'type': kind}])


def test_lower_generation_changes_exact_balance_and_preserves_load_and_plan():
    plan, registry = fixture()
    before = deepcopy(plan.to_dict())
    nominal = spacecraft_resource_trace(plan)[2]['battery_charge_ah']
    fault = {'type': 'solar_generation_low', 'solar_generation_w': [
        {'start_s': 0., 'end_s': 3., 'value': 1000.}, {'start_s': 3., 'end_s': 6., 'value': 0.}]}
    compile_failures(plan.scenario, [fault], registry=registry)
    variant = plan.clone(); apply_failures(variant, [fault])
    errors, trace, final = spacecraft_resource_trace(variant)
    assert not errors
    assert final['battery_charge_ah'] == pytest.approx(nominal - (1000.*3 + 2000.*3)/(28.*3600))
    assert all(row['load_w'] == 280. for row in trace)
    assert any(row['time_s'] == 3. for row in trace)  # Граница события входит в сетку с шагом 2 s.
    assert plan.to_dict() == before


def test_panel_loss_preserves_user_unshadowed_sun_tracking_assumption():
    plan, registry = fixture()
    resources = plan.scenario.config['resources']
    del resources['solar_generation_w']; resources['solar_array'] = navigator_heritage_array(bus_efficiency=.9)
    nominal = spacecraft_resource_trace(plan)[1][0]['solar_w']
    before = deepcopy(resources['solar_array'])
    fault = {'type': 'solar_generation_low', 'degradation_fraction': .65}
    compile_failures(plan.scenario, [fault], registry=registry)
    apply_failures(plan, [fault])
    assert resources['solar_array'] == before | {'degradation_fraction': .65}
    trace = spacecraft_resource_trace(plan)[1]
    assert trace[0]['solar_w'] == pytest.approx(nominal * .35 / (1-before['degradation_fraction']))
    assert trace[0]['solar_illumination_model'] == 'sun_tracking_unshadowed'


def test_capacity_loss_uses_explicit_charge_and_never_clamps_or_weakens_limits():
    plan, registry = fixture()
    battery = plan.scenario.config['resources']['battery']
    fault = {'type': 'battery_capacity_degraded', 'capacity_ah': 55., 'initial_charge_ah': 50.}
    compile_failures(plan.scenario, [fault], registry=registry)
    original = dict(battery)
    apply_failures(plan, [fault])
    assert battery == original | {'capacity_ah': 55., 'initial_charge_ah': 50.}
    errors, trace, final = spacecraft_resource_trace(plan)
    assert not errors
    assert final['battery_charge_ah'] == pytest.approx(50 + (2000.-280.) * 6/(28.*3600))
    assert trace[-1]['battery_reserve_margin_ah'] == pytest.approx(final['battery_charge_ah'] - original['reserve_ah'])


@pytest.mark.parametrize('fault', [
    {'type': 'battery_capacity_degraded', 'capacity_ah': 55.},
    {'type': 'battery_capacity_degraded', 'capacity_ah': 55., 'initial_charge_ah': 60.},
    {'type': 'battery_capacity_degraded', 'capacity_ah': 55., 'initial_charge_ah': float('nan')},
    {'type': 'battery_capacity_degraded', 'capacity_ah': 75., 'initial_charge_ah': 60.},
    {'type': 'battery_capacity_degraded', 'capacity_ah': 55., 'initial_charge_ah': 50., 'at_s': 3.},
    {'type': 'solar_generation_low', 'solar_generation_w': [{'start_s': 0., 'end_s': 6., 'value': 2100.}]},
    {'type': 'solar_generation_low', 'solar_generation_w': [{'start_s': 1., 'end_s': 6., 'value': 1000.}]},
    {'type': 'solar_generation_low', 'solar_generation_w': [{'start_s': 0., 'end_s': 6., 'value': True}]},
    {'type': 'solar_generation_low', 'solar_generation_w': None},
    {'type': 'unknown'},
])
def test_invalid_fault_rejected_without_mutation(fault):
    plan, registry = fixture(); before = plan.to_dict()
    with pytest.raises(PlannerError):
        compile_failures(plan.scenario, [fault], registry=registry)
    assert plan.to_dict() == before


def test_conflicts_overlapping_raw_paths_duplicate_faults_and_past_are_rejected():
    plan, registry = fixture()
    fault = {'type': 'battery_capacity_degraded', 'capacity_ah': 55., 'initial_charge_ah': 50.}
    config = {'fault_strata': [{'failures': [fault], 'changes': [{'path': ['resources', 'battery'], 'value': {}}]}]}
    with pytest.raises(PlannerError, match='FAULT_PARAMETER_CONFLICT'):
        validate_named_failures(plan.scenario, registry, config)
    with pytest.raises(PlannerError, match='SPACECRAFT_FAULT_INVALID'):
        compile_failures(plan.scenario, [fault, fault])
    plan.scenario.config['past_until_s'] = 1.
    with pytest.raises(PlannerError, match='SPACECRAFT_FAULT_INVALID'):
        compile_failures(plan.scenario, [fault])
