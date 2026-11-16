"""КРСДБ §21: 18 заданных samples/3×3 beam, с полным native ARIADNA; без SOAP и длительных миссий."""

from copy import deepcopy
from types import SimpleNamespace as NS

import numpy as np
import pytest

from mission_planner.errors import PlannerError
from mission_planner.plugins.science.svlbi import VisibilityObservationEngine, VisibilityScienceEngine
from mission_planner.plugins.science.svlbi_geometry import GeometryObservationEngine, GeometryScienceEngine, dirty_beam
from mission_planner.plugins.science.svlbi_records import geometry_record, validate_observation_record
from interferometry.test_svlbi_sequence import execution
from interferometry.svlbi_cases import scientific_plan as plan


def geometry_execution():
    schedule = plan(3)
    config = schedule.scenario.config
    source = config['science']['sky_model']['source_id']
    config['science'] = {'delay_model': deepcopy(config['science']['delay_model']), 'bands': {'GP3': {'frequency_hz': 100e9}}, 'geometry': {
        'source_id': source, 'sample_interval_s': 5., 'max_samples': 18,
        'beam_weighting': 'equal_samples',
        'beam_grid': {'shape': [3, 3], 'pixel_direction_cosine': 1e-8, 'max_pixels': 9}}}
    for station in config['stations']:
        station.pop('sefd_jy')
    schedule.scenario.profile.observation = 'uv_geometry'
    schedule.scenario.profile.science = 'uv_beam'
    result = execution(schedule)
    result.executed_actions = [a.clone() for a in schedule.actions]
    return result


def test_geometry_only_never_constructs_noise_image_covariance_or_solver(monkeypatch):
    from mission_planner.plugins.science import svlbi
    data = geometry_execution()
    before = data.to_dict()
    def forbidden(*args, **kwargs): pytest.fail('Geometry-only reached visibility/image computation')
    for name in ('image_grid', 'averaged_operator', 'baseline_noise_jy', 'gaussian_sample', 'covariance_matrix', 'lsq_linear'):
        monkeypatch.setattr(svlbi, name, forbidden)
    dataset = GeometryObservationEngine().generate(data)
    assert len(dataset.records) == 18 and dataset.fidelity == 'geometry_only'
    assert dataset.arrays.keys() == {'uvw_lambda', 'delay_polynomials'}
    assert dataset.provenance['delay_model']['model'] == 'Interferometer_Delay_Model'
    assert data.to_dict() == before
    assert GeometryObservationEngine().generate(data, seed=999).to_dict() == dataset.to_dict()
    for row in dataset.records:
        assert validate_observation_record(row) is row
        assert row['visibility_real'] is row['visibility_imag'] is row['sigma_visibility'] is None
        assert row['spacecraft_state']['position_m'][0] == pytest.approx(1e8 + 100 * row['time_s'])
        assert row['spacecraft_state']['velocity_m_s'] == pytest.approx([100., 0., 0.])
    result = GeometryScienceEngine().infer(dataset)
    assert result.inference['dirty_beam'][1][1] == pytest.approx(1.)
    assert result.fidelity == 'geometry_only'
    assert not any('image_' in key or 'snr' in key.lower() or 'fisher' in key for key in result.metrics)
    assert {row['label_kind'] for row in result.provenance['training_labels']['metrics'].values()} == {'fast_estimate'}
    with pytest.raises(PlannerError, match='SCIENCE_PROFILE_MISMATCH'):
        VisibilityScienceEngine().infer(dataset)


def test_equal_sample_beam_matches_single_baseline_cosine_without_dense_operator():
    grid = {'shape': [3, 3], 'pixel_direction_cosine': .25, 'max_pixels': 9}
    expected = np.tile([0., 1., 0.], (3, 1))
    np.testing.assert_allclose(dirty_beam([[1., 0., 0.]], grid), expected, atol=1e-15)
    np.testing.assert_allclose(dirty_beam([[1., 0., 0.], [-1., 0., 0.]], grid), expected, atol=1e-15)


@pytest.mark.parametrize('damage', ['failed_service', 'failed_calibration', 'station_off', 'no_scans'])
def test_geometry_uses_execution_and_calibration_masks(damage):
    data = geometry_execution()
    if damage == 'station_off':
        data.schedule.scenario.config['stations'][0]['available'] = False
    else:
        kind = {'failed_service': 'service_scan', 'failed_calibration': 'calibration_scan', 'no_scans': 'science_scan'}[damage]
        excluded = [a.name for a in data.executed_actions if a.kind == kind]
        if damage == 'failed_service': excluded = excluded[:1]
        data.executed_actions = [a for a in data.executed_actions if a.name not in excluded]
        data.success = False
    dataset = GeometryObservationEngine().generate(data)
    assert len(dataset.records) == (12 if damage in ('station_off', 'failed_service') else 0)
    result = GeometryScienceEngine().infer(dataset)
    assert result.metrics['observations'] == len(dataset.records)
    if not dataset.records:
        assert 'dirty_beam' not in result.inference and result.metrics['max_projected_baseline_lambda'] is None


@pytest.mark.parametrize('field,value', [('sample_interval_s', 0.), ('sample_interval_s', True),
    ('sample_interval_s', float('nan')), ('max_samples', 0), ('max_samples', 2.5),
    ('beam_weighting', 'uniform'), ('beam_grid', {'shape': [10001, 10001], 'pixel_direction_cosine': 1e-9, 'max_pixels': 9}),
    ('beam_grid', {'shape': [2, 3], 'pixel_direction_cosine': 1e-8, 'max_pixels': 9})])
def test_invalid_geometry_rejected_before_any_geometry_or_arrays(monkeypatch, field, value):
    from mission_planner.plugins.science import svlbi_geometry
    data = geometry_execution()
    data.schedule.scenario.config['science']['geometry'][field] = value
    def forbidden(*args, **kwargs): pytest.fail('Invalid geometry reached allocation')
    monkeypatch.setattr(svlbi_geometry, 'observation_geometry', forbidden)
    with pytest.raises(PlannerError, match='SVLBI_GEOMETRY_INVALID'):
        GeometryObservationEngine().generate(data)


def test_geometry_sample_budget_and_saved_record_identity_are_enforced():
    data = geometry_execution()
    data.schedule.scenario.config['science']['geometry']['max_samples'] = 1
    with pytest.raises(PlannerError, match='SCIENCE_MEMORY_BUDGET'):
        GeometryObservationEngine().generate(data)
    dataset = GeometryObservationEngine().generate(geometry_execution())
    dataset.records[0]['u_lambda'] += 1.
    with pytest.raises(PlannerError, match='SVLBI_GEOMETRY_INVALID'):
        GeometryScienceEngine().infer(dataset)


def test_full_visibility_uses_public_record_fields_and_required_noise():
    dataset = VisibilityObservationEngine().generate(execution(plan(3)))
    assert len(dataset.records) == 18
    for row in dataset.records:
        assert validate_observation_record(row) is row
        assert row['level'] == 'visibility_and_image' and row['sigma_visibility'] > 0
        assert 'station_id' not in row and 'source_id' not in row and 'uvw_lambda' not in row
    assert dataset.provenance['record_units']['visibility_real'] == 'Jy'
    assert dataset.provenance['complex_covariance_order'] == 'all_real_then_all_imag'
    broken = deepcopy(dataset.records[0]); broken['visibility_real'] = None
    with pytest.raises(PlannerError, match='SVLBI_OBSERVATION_INVALID'):
        validate_observation_record(broken)
    geometric = geometry_execution()
    with pytest.raises(PlannerError, match='SVLBI_GROUND_ARRAY_INVALID'):
        VisibilityObservationEngine().generate(geometric)


def test_geometry_station_evidence_does_not_imply_sensitivity_or_calibration_quality():
    from mission_planner.plugins.science.astrometry.ground_array import validate_ground_array
    from mission_planner.plugins.scheduler.spacecraft.observation_sequence import sequence_violations
    data = geometry_execution()
    scenario = data.schedule.scenario
    scenario.sandbox = False
    with pytest.raises(PlannerError, match='SVLBI_GROUND_EVIDENCE_REQUIRED'):
        validate_ground_array(scenario, require_sensitivity=False)
    for station in scenario.config['stations']:
        station['provenance'] = {'synthetic': False, 'coordinates': 'fixture:coordinates',
            'availability': 'fixture:availability', 'bands': 'fixture:bands'}
    assert validate_ground_array(scenario, require_sensitivity=False)
    # Разрешение геометрии не отменяет исходный строгий контракт L2/visibility.
    assert 'SVLBI_GROUND_ARRAY_INVALID' in {violation.code for violation in sequence_violations(data.schedule)}
    scenario.config['stations'][0]['sefd_jy'] = {'GP3': -1.}
    with pytest.raises(PlannerError, match='SVLBI_GROUND_ARRAY_INVALID'):
        validate_ground_array(scenario, require_sensitivity=False)


@pytest.mark.parametrize('parameters', [{}, {'service_goal_id': 'service'}])
def test_public_record_preserves_si_offset_through_utc_leap_second(parameters):
    row = geometry_record(scenario=NS(epoch_utc='2016-12-31T23:59:59Z'),
        action=NS(name='scan', target_id='target', parameters=parameters),
        station={'station_id': 'A'}, band='GP3', begin=.5, end=1.5, frequency=100e9, uvw=[1., 2., 3.],
        orbit=lambda t, derivative=0: np.array([10. + t, 0., 0.]) if not derivative else np.array([1., 0., 0.]),
        calibration=None, level='geometry_only')
    assert row['time_utc'] == '2016-12-31T23:59:60.000000000Z'
    assert validate_observation_record(row) is row
    assert row['service_goal_id'] == parameters.get('service_goal_id')
    assert row['calibration_status'] == 'not_requested'


def test_public_msb_roundtrip_and_plots_need_no_scenario_specific_operation(tmp_path):
    import runpy
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.storage.local_project_store import ProjectStore
    from mission_planner.adapters.web.plots import render_plot
    from mission_planner.plugins.science.visibility_views import provide_visibility_plot
    store = ProjectStore(tmp_path / 'data')
    planner = MissionPlanner(store.create('geometry'), artifact_store=store, run_directory=tmp_path/'run')
    source = geometry_execution()
    before = source.to_dict()
    example = runpy.run_path('tutorials/scenarios/08_svlbi_geometry.py')['geometry_from_execution']
    dataset, result = example(planner, source, geometry=source.schedule.scenario.config['science']['geometry'])
    assert source.to_dict() == before
    assert result.fidelity == dataset.fidelity == 'geometry_only'
    assert provide_visibility_plot(result, 'image') is None
    assert render_plot(result, 'uv').startswith(b'\x89PNG')
    assert render_plot(result, 'beam').startswith(b'\x89PNG')
    store.save(planner.project.name, planner.project)
    restored = store.open(planner.project.name).get_item(result.name)
    assert restored.to_dict() == result.to_dict()
