"""RF/IF и запись; научные случаи явно используют полную ARIADNA без сети."""

from copy import deepcopy

import numpy as np
import pytest

from planner.errors import PlannerError
from tests.planner.fixtures.receiver_inputs import receiver_bands
from planner.physics.instrumentation.instrument_bands import validate_frequency
from planner.physics.instrumentation.instrument_bands import validate_receiver_bands
from planner.plugins.science.svlbi import VisibilityObservationEngine
from planner.plugins.twin.spacecraft.spacecraft_resources import recording_rates
from planner.plugins.science.astrometry.calibration_updates import apply_flux_snapshot
from planner.plugins.science.astrometry.calibration_updates import with_calibration_catalogue
from planner.plugins.science.astrometry.calibration_updates import validate_catalogue_frequencies
from tests.planner.astrometry.test_calibration_updates import inputs
from tests.planner.astrometry.test_calibration_updates import ASSIGNMENT
from tests.planner.interferometry.test_svlbi_sequence import execution
from tests.planner.interferometry.svlbi_cases import scientific_plan


def test_non_spectral_calibration_does_not_require_radio_receiver_model(inputs):
    catalogue, snapshot = inputs
    before = catalogue.to_dict()
    validate_catalogue_frequencies(catalogue, None)
    assert catalogue.to_dict() == before
    updated = apply_flux_snapshot(catalogue, snapshot, [ASSIGNMENT], receiver_bands=receiver_bands())
    with pytest.raises(PlannerError, match='RECEIVER_CONFIGURATION_INVALID'):
        validate_catalogue_frequencies(updated, None)


def test_explicit_receiver_inputs_are_independent_and_remain_editable():
    from tests.planner.fixtures.interferometry import demo_intent
    intent = demo_intent(scan_count=3)
    config = intent.scenario.config['receiver_bands']
    assert config == receiver_bands()
    config['GP5']['rf_range_ghz'][0] = 275.
    assert receiver_bands()['GP5']['rf_range_ghz'] == [300., 373.]
    assert type(intent).from_dict(intent.to_dict()).scenario.config['receiver_bands'] == config


@pytest.mark.parametrize('value', [
    None, {}, {'': {'rf_range_ghz': [1., 2.], 'max_bandwidth_hz': 1e6}},
    {'GP3': {'rf_range_ghz': [84., 116.]}},
    *[{'GP3': {'rf_range_ghz': pair, 'max_bandwidth_hz': 4e9}} for pair in
      ([116., 84.], [84., 84.], [False, 116.], ['84', 116.], [84., float('inf')], [84.], [0., 116.])],
    *[{'GP3': {'rf_range_ghz': [84., 116.], 'max_bandwidth_hz': maximum}} for maximum in
      (True, -1., float('nan'), float('inf'), '4e9', 40e9)],
])
def test_invalid_receiver_configuration_has_no_constant_fallback(value):
    with pytest.raises(PlannerError, match='RECEIVER_CONFIGURATION_INVALID'):
        validate_receiver_bands(value)


@pytest.mark.parametrize('frequency,width,accepted', [
    (302e9, 4e9, True), (371e9, 4e9, True),
    (301e9, 4e9, False), (372e9, 4e9, False), (320e9, 5e9, False),
    (320e9, -1., False), (True, 1., False), (float('nan'), 1., False),
    (320e9, float('inf'), False), (300e9, 0., True),
])
def test_entire_passband_and_if_limit_are_checked(frequency, width, accepted):
    if accepted:
        validate_frequency(receiver_bands(), 'GP5', frequency, width)
    else:
        with pytest.raises(PlannerError, match='BAND_INVALID'):
            validate_frequency(receiver_bands(), 'GP5', frequency, width)


def gp5_schedule():
    """Три заданных скана; меняется только приёмный диапазон и явные SEFD."""
    schedule = scientific_plan(3)
    for item in [*schedule.actions, *schedule.goals.get_items()]:
        if 'bands' in item.parameters:
            item.parameters['bands'] = ['GP5']
    config = schedule.scenario.config
    science = config['science']
    science['bands']['GP5'] = science['bands'].pop('GP3') | {'frequency_hz': 298e9, 'bandwidth_hz': 4e9}
    science['spacecraft_sefd_jy']['GP5'] = science['spacecraft_sefd_jy'].pop('GP3')
    for station in config['stations']:
        station['bands'] = ['GP5']
        station['sefd_jy']['GP5'] = station['sefd_jy'].pop('GP3')
    return schedule


def test_l4_uses_configured_gp5_range_and_max_if_bandwidth():
    schedule = gp5_schedule()
    observer = VisibilityObservationEngine()
    with pytest.raises(PlannerError, match='BAND_INVALID'):
        observer.generate(execution(schedule))
    schedule.scenario.config['receiver_bands']['GP5']['rf_range_ghz'][0] = 275.
    data = observer.generate(execution(schedule))
    assert len(data.records) == 18
    assert all(row['frequency_hz'] == 298e9 and row['band'] == 'GP5' for row in data.records)
    assert data.scenario.config['receiver_bands']['GP5']['rf_range_ghz'] == [275., 373.]
    schedule.scenario.config['science']['bands']['GP5']['bandwidth_hz'] = 6e9
    with pytest.raises(PlannerError, match='BAND_INVALID'):
        observer.generate(execution(schedule))
    schedule.scenario.config['receiver_bands']['GP5']['max_bandwidth_hz'] = 6e9
    wider = observer.generate(execution(schedule))
    # Та же длительность/SEFD: радиометрический шум масштабируется с B^(-1/2).
    assert wider.records[0]['sigma_visibility'] / data.records[0]['sigma_visibility'] == pytest.approx((4/6)**.5)


def test_invalid_spectrum_fails_before_image_array(monkeypatch):
    from planner.plugins.science import svlbi
    schedule = gp5_schedule()
    monkeypatch.setattr(svlbi, 'image_grid', lambda *_: pytest.fail('Spectrum preflight must run first'))
    with pytest.raises(PlannerError, match='BAND_INVALID'):
        VisibilityObservationEngine().generate(execution(schedule))


def test_recording_counts_components_and_streams_not_rf_width():
    real = {'sample_rate_hz': 4e9, 'bits_per_sample': 2, 'streams': 2,
            'representation': 'real', 'group_fractions': [.25, .75]}
    iq = real | {'sample_rate_hz': 2e9, 'representation': 'iq', 'streams': 1}
    # 16 Gbit/s real + 8 Gbit/s IQ = 3 GB/s; 6 s = 18 GB.
    rates = recording_rates([real, iq], 2)
    np.testing.assert_equal(rates, [.75e9, 2.25e9])
    assert sum(rates) * 6 == 18e9
    # RF полоса не является входом арифметики дискретных записанных потоков.
    assert sum(recording_rates([real | {'rf_range_ghz': [275., 373.]}], 2)) == 2e9


@pytest.mark.parametrize('bits', [True, 2., '2', 1, 4])
def test_project_quantization_is_explicit_integer_two_bits(bits):
    stream = dict(sample_rate_hz=10., bits_per_sample=bits, streams=1,
                  representation='real', group_fractions=[1.])
    with pytest.raises(PlannerError, match='SAMPLING_INVALID'):
        recording_rates([stream], 1)


def test_offline_flux_uses_supplied_band_limits_and_preserves_them(inputs):
    catalogue, snapshot = inputs
    receivers = receiver_bands()
    receivers['GP4']['rf_range_ghz'][0] = 234.
    with pytest.raises(PlannerError, match='CALIBRATION_UPDATE_INVALID') as error:
        apply_flux_snapshot(catalogue, snapshot, [ASSIGNMENT], receiver_bands=receivers)
    assert error.value.details['detail'].startswith('0114_BAND_INVALID:')
    receivers['GP4']['rf_range_ghz'][0] = 230.
    updated = apply_flux_snapshot(catalogue, snapshot, [ASSIGNMENT], receiver_bands=receivers)
    assert updated.provenance['receiver_bands'] == receivers
    receivers['GP4']['rf_range_ghz'][0] = 235.
    assert updated.provenance['receiver_bands']['GP4']['rf_range_ghz'][0] == 230.


@pytest.mark.parametrize('scenario_name', ['spacecraft', 'svlbi'])
def test_catalogue_is_revalidated_against_current_instrument_before_l2(inputs, scenario_name):
    from tests.planner.fixtures.spacecraft import demo_intent as sd
    from tests.planner.fixtures.interferometry import demo_intent as vlbi
    from planner.plugins.scheduler.spacecraft.spacecraft_calibration import calibration_sources
    from planner.plugins.scheduler.spacecraft.interferometry_calibration import catalogue as vlbi_catalogue
    catalogue, snapshot = inputs
    updated = apply_flux_snapshot(catalogue, snapshot, [ASSIGNMENT], receiver_bands=receiver_bands())
    intent = (sd if scenario_name == 'spacecraft' else vlbi)()
    before = deepcopy(intent.to_dict())
    intent.scenario.config['receiver_bands']['GP4']['rf_range_ghz'][0] = 234.
    with pytest.raises(PlannerError, match='BAND_INVALID'):
        with_calibration_catalogue(intent, updated)
    intent = type(intent).from_dict(before)
    accepted = with_calibration_catalogue(intent, updated)
    accepted.scenario.config['receiver_bands']['GP4']['rf_range_ghz'][0] = 234.
    with pytest.raises(PlannerError, match='BAND_INVALID'):
        (calibration_sources if scenario_name == 'spacecraft' else vlbi_catalogue)(accepted.scenario)


def test_new_receiver_names_use_explicit_frequency_limits():
    receivers = {'my-radio': {'rf_range_ghz': [2., 4.], 'max_bandwidth_hz': 1e7}}
    validate_frequency(receivers, 'my-radio', 3e9, 1e7)
    with pytest.raises(PlannerError, match='BAND_INVALID'):
        validate_frequency(receivers, 'my-radio', 4e9, 1e7)
