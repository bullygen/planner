"""Full native ARIADNA for explicit synthetic space-Earth L3 input and science.

L3 rows are labelled test data; this suite does not claim SOAP flight dynamics.
The separate short native SOAP-to-ARIADNA control supplies that integration evidence.
"""


import numpy as np
import pytest
from interferometry.svlbi_cases import scientific_execution

from mission_planner.errors import PlannerError
from mission_planner.plugins.science.astrometry.ariadna import PolynomialResult
from mission_planner.plugins.science.astrometry.ariadna_cfx import instant
from mission_planner.plugins.science.spacecraft.ariadna_orbit import AriadnaSpaceProgram
from mission_planner.plugins.science.svlbi import VisibilityObservationEngine
from mission_planner.plugins.science.svlbi_geometry import GeometryObservationEngine




@pytest.fixture(scope='module')
def native_data():
    execution = scientific_execution()
    return execution, VisibilityObservationEngine().generate(execution, seed=42)


def test_visibility_centers_and_quadrature_use_native_polynomials(native_data):
    execution, data = native_data
    assert len(data.records) == 2
    assert data.provenance['delay_model']['model'] == 'Interferometer_Delay_Model'
    assert data.provenance['delay_model']['orbit_coverage']['extrapolation'] is False
    polynomials = PolynomialResult(data.arrays['delay_polynomials'], data.provenance['delay_model'])
    from astropy.time import Time
    epoch = Time(execution.schedule.scenario.epoch_utc)
    for record in data.records:
        mjd, utc, *_ = instant(epoch, record['time_s'])
        expected = polynomials.baseline('BADARY', 'RASTRON', 'source0', mjd=mjd, utc=utc)
        assert record['delay_model'] == 'ariadna' and record['delay_s'] == expected['delay_s']
        np.testing.assert_array_equal([record[key] for key in ('u_lambda', 'v_lambda', 'w_lambda')],
                                      np.asarray([expected[key] for key in ('u_s', 'v_s', 'w_s')]) * record['frequency_hz'])
    assert np.asarray(data.arrays['uvw_quadrature_lambda']).shape == (2, 4, 3)
    # A unit point source at phase centre gives unit mean regardless of baseline.
    np.testing.assert_allclose([row['truth_real_jy'] for row in data.records], 1., atol=1e-15)


def test_geometry_and_visibility_share_native_uvw_without_loading_noise(native_data, monkeypatch):
    execution, vis = native_data
    from mission_planner.plugins.science import svlbi
    def forbidden(*args, **kwargs):
        pytest.fail('Geometry-only invoked a noise/image model')
    for name in ('image_grid', 'averaged_operator', 'baseline_noise_jy', 'gaussian_sample'):
        monkeypatch.setattr(svlbi, name, forbidden)
    geometry = GeometryObservationEngine().generate(execution)
    np.testing.assert_array_equal(geometry.arrays['uvw_lambda'], vis.arrays['uvw_lambda'])
    assert geometry.provenance['delay_model'] == vis.provenance['delay_model']
    assert all(row['visibility_real'] is row['sigma_visibility'] is None for row in geometry.records)


def test_sparse_native_measurements_do_not_claim_identifiable_image(native_data):
    from mission_planner.plugins.science.svlbi import VisibilityScienceEngine
    result = VisibilityScienceEngine().infer(native_data[1])
    assert result.metrics['identifiable'] is False
    assert result.metrics['observations'] == 2


@pytest.mark.parametrize('case,code', [('padding', 'DELAY_MODEL_ORBIT_COVERAGE'),
                                    ('gap', 'DELAY_MODEL_ORBIT_GAP'), ('units', 'DELAY_MODEL_ORBIT_UNITS'),
                                    ('frame', 'DELAY_MODEL_CONFIG_INVALID')])
def test_incomplete_or_ambiguous_l3_is_rejected_before_native(case, code, monkeypatch):
    execution = scientific_execution()
    if case == 'padding':
        execution.telemetry = execution.telemetry[20:40]
    elif case == 'gap':
        execution.telemetry = [row for row in execution.telemetry if row['time_s'] != 20.]
    elif case == 'units':
        execution.telemetry_units['coord_x'] = 'm'
    else:
        execution.schedule.scenario.config['science']['delay_model']['orbit_frame'] = 'ITRF'
    from mission_planner.plugins.science.spacecraft import ariadna_orbit
    monkeypatch.setattr(ariadna_orbit, 'compute_polynomials', lambda **kw: pytest.fail('Invalid orbit reached native'))
    with pytest.raises(PlannerError, match=code):
        AriadnaSpaceProgram(execution, [a for a in execution.executed_actions if a.kind == 'science_scan']).calculate()
