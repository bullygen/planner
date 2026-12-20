"""Training §4: принадлежность telemetry и время snapshot; только заданные числа."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.runtime.extensions import ApplicationPlugin
from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.environment.adapters import (
    AntennaTrainingDomain,
    SpacecraftTrainingDomain,
)
from planner.plugins.training.graph_transformer.model.graph import STATE_FEATURES, prefix_state
from tests.fixtures.dataset import FixtureTrainingDomain


def values(adapter, *, scenario='laboratory', config=None, prefix=(), telemetry=()):
    if isinstance(adapter, NS):
        complete = FixtureTrainingDomain()
        complete.__dict__.update(vars(adapter))
        adapter = complete
    intent = NS(scenario=NS(scenario=scenario, horizon_s=20., config=config or {}),
                goals=NS(get_items=lambda: [1, 2]))
    plugins = (ApplicationPlugin(name='fixture', training_domains={scenario: adapter}),)
    # Итератор установленных плагинов читается один раз для всего префикса.
    result = prefix_state(intent, prefix, telemetry, plugins=iter(plugins))
    return {name: result[2*i:2*i+2] for i, name in enumerate(STATE_FEATURES)}


def native_row():
    return {'time_s': 5., 'coord_x': 1., 'coord_y': 2., 'coord_z': 3.,
        'vel_x': 4., 'vel_y': 5., 'vel_z': 6., 'quat_w': 1., 'quat_x': 0., 'quat_y': 0., 'quat_z': 0.,
        'ang_x': 2., 'ang_y': 6., 'ang_z': 12., 'rw_1': -2., 'rw_2': -4., 'rw_x': 100.,
        'temperature_k': 99., 'battery_charge_ah': 13.}


def test_unknown_instrument_controls_channel_meaning_and_does_not_inherit_soap():
    initial = {'temperature_k': 12.}
    observed = []
    def measured(scenario, row):
        observed.append(row)
        return {'temperature_k': row['thermometer_reading']}
    adapter = NS(initial_features=lambda scene: initial, measured_features=measured)
    row = {**native_row(), 'thermometer_reading': 15.}
    original = deepcopy(row)
    result = values(adapter, prefix=[NS(get_end_s=lambda: 5.)], telemetry=[row])
    assert result['temperature_k'] == [15., 1.]  # raw temperature_k=99 не перезаписывает адаптер.
    assert all(result[name] == [0., 0.] for name in ('position_km_0', 'velocity_km_s_0', 'quaternion_0',
        'angular_velocity_0', 'wheel_momentum_max_nms', 'battery_charge_ah'))
    assert initial == {'temperature_k': 12.} and row == original and observed == [row]


@pytest.mark.parametrize('prefix_end,expected', [(None, 7.), (3., 7.), (9., 9.)])
def test_custom_snapshot_time_is_respected_and_past_or_future_rows_are_not_used(prefix_end, expected):
    initial = {'elapsed_s': 7., 'temperature_k': 17.}
    observed = []
    def measured(scene, row):
        observed.append(row['time_s'])
        return {'temperature_k': row['sample']}
    adapter = NS(initial_features=lambda scene: initial, measured_features=measured)
    telemetry = [{'time_s': 10., 'sample': 100.}, {'time_s': 6., 'sample': -100.}, {'time_s': 8., 'sample': 18.}]
    prefix = [] if prefix_end is None else [NS(get_end_s=lambda: prefix_end)]
    result = values(adapter, prefix=prefix, telemetry=telemetry)
    assert result['elapsed_s'] == [expected, 1.] and result['remaining_s'] == [20.-expected, 1.]
    assert result['temperature_k'] == [18. if expected == 9. else 17., 1.]
    assert observed == ([8.] if expected == 9. else [])
    assert initial == {'elapsed_s': 7., 'temperature_k': 17.}


@pytest.mark.parametrize('time', [True, None, -1., 21., float('nan'), float('inf')])
def test_bad_snapshot_time_is_not_a_zero_epoch(time):
    adapter = NS(initial_features=lambda scene: {'elapsed_s': time})
    with pytest.raises(PlannerError, match='TRAINING_FEATURE_INVALID'):
        values(adapter)


@pytest.mark.parametrize('scenario', ['spacecraft', 'svlbi'])
def test_soap_adapter_retains_known_native_channels_and_ignores_future(scenario):
    row = native_row()
    result = values(SpacecraftTrainingDomain(), scenario=scenario,
        config={'soap_payload': {'spacecraft': {'inertia_tensor': [2., 3., 4.]}}},
        prefix=[NS(get_end_s=lambda: 5.)], telemetry=[{**row, 'time_s': 6., 'rw_2': 999.}, row])
    assert [result[f'angular_velocity_{i}'] for i in range(3)] == [[1., 1.], [2., 1.], [3., 1.]]
    assert [result[f'position_km_{i}'][0] for i in range(3)] == [1., 2., 3.]
    assert [result[f'velocity_km_s_{i}'][0] for i in range(3)] == [4., 5., 6.]
    assert [result[f'quaternion_{i}'][0] for i in range(4)] == [1., 0., 0., 0.]
    assert result['wheel_momentum_max_nms'] == [4., 1.]
    assert result['battery_charge_ah'] == [13., 1.] and result['temperature_k'] == [99., 1.]


def test_explicit_soap_rates_are_used_without_body_momentum_or_inertia():
    result = values(SpacecraftTrainingDomain(), scenario='spacecraft',
        prefix=[NS(get_end_s=lambda: 5.)],
        telemetry=[{'time_s': 5., 'omega_x': .01, 'omega_y': -.02, 'omega_z': 0.}])
    assert [result[f'angular_velocity_{i}'] for i in range(3)] == [[.01, 1.], [-.02, 1.], [0., 1.]]


def test_invalid_explicit_rates_do_not_gain_values_from_other_channels():
    row = {**native_row(), 'omega_x': .01, 'omega_y': float('nan'), 'omega_z': None,
           'rw_1': True, 'rw_2': float('inf')}
    result = values(SpacecraftTrainingDomain(), scenario='svlbi',
        config={'soap_payload': {'spacecraft': {'inertia_tensor': [2., 3., 4.]}}},
        prefix=[NS(get_end_s=lambda: 5.)], telemetry=[row])
    assert result['angular_velocity_0'] == [.01, 1.]
    assert result['angular_velocity_1'] == [0., 0.] and result['angular_velocity_2'] == [0., 0.]
    assert result['wheel_momentum_max_nms'] == [0., 0.]


def test_canonical_rate_has_priority_over_native_alias():
    result = values(SpacecraftTrainingDomain(), scenario='spacecraft',
        prefix=[NS(get_end_s=lambda: 5.)],
        telemetry=[{'time_s': 5., 'omega_x': .01, 'angular_velocity_0': .02}])
    assert result['angular_velocity_0'] == [.02, 1.]


def test_antenna_owns_resume_time_and_does_not_gain_spacecraft_resources():
    row = {**native_row(), 'time_s': 7., 'elevation_margin_deg': 2.}
    result = values(AntennaTrainingDomain(), scenario='antennaarray', config={
        'stations': [{'available': True}, {'available': False}], 'antenna_execution': {'resume_s': 7.}},
        telemetry=[row])
    assert result['elapsed_s'] == [7., 1.] and result['available_resource_fraction'] == [.5, 1.]
    assert result['elevation_margin_deg'] == [2., 1.]
    assert all(result[key] == [0., 0.] for key in ('quaternion_0', 'wheel_momentum_max_nms', 'battery_charge_ah'))


def test_missing_or_nonfinite_measurements_do_not_become_zero_physics():
    adapter = NS(initial_features=lambda scene: {'temperature_k': float('nan'), 'propellant_kg': True},
                 measured_features=lambda scene, row: {})
    result = values(adapter)
    assert result['temperature_k'] == result['propellant_kg'] == result['battery_charge_ah'] == [0., 0.]
