"""Independent bin integration, channel/reference covariance and identifiability."""
import numpy as np
import pytest
from scipy.integrate import quad
from scipy.linalg import solve_triangular
from scipy.optimize import least_squares

from planner.errors import PlannerError
from planner.physics.instrumentation.spectral_line import gaussian_channels
from tests.planner.spacecraft.test_single_dish_radiometry import infer, on_off_fixture


def instrument():
    twin = on_off_fixture()
    scene = twin.schedule.snapshot
    scene.config['receiver_bands'] = {'test-band': {'rf_range_ghz': [90., 110.], 'max_bandwidth_hz': 1e6}}
    config = scene.config['science']['radiometer']
    records = config['parameter_registry']['parameters']
    flux = next(row for row in records if row['parameter_id'] == 'flux')
    for name, unit, value in [('line', 'Jy', 38.), ('center', 'Hz', 100e9 + 70000.),
                              ('width', 'Hz', 80000.), ('slope', 'Jy', 2.), ('ref_slope', 'Jy', -1.)]:
        records.append({**flux, 'parameter_id': name, 'quantity': 'frequency' if unit == 'Hz' else 'flux_density',
                        'unit': unit, 'value': value})
    edges = np.linspace(100e9 - 5e5, 100e9 + 5e5, 25)
    # Unequal rectangular channels also exercise the thermal variance scaling.
    edges[1:-1:2] += 8000.
    response = .25*np.eye(22, 24) + .5*np.eye(22, 24, 1) + .25*np.eye(22, 24, 2)
    config['line_spectrum'] = {
        'band': 'test-band', 'target_id': 'source', 'frequency_frame': 'receiver',
        'edges_hz': edges.tolist(), 'response': response.tolist(), 'amplitude_parameter': 'line',
        'center_parameter': 'center', 'sigma_parameter': 'width',
        'slope_parameters': {'source': 'slope', 'reference': 'ref_slope'},
        'fit': {'initial_center_hz': 100e9, 'initial_sigma_hz': 120000., 'sigma_bounds_hz': [25000., 300000.], 'flux_scale_jy': 10.}}
    config['measurement_assumptions'] = 'unresolved_gaussian_line; linear_continuum; rectangular_channels; independent_thermal_noise'
    return twin, config


def integrate(edges, function):
    return np.array([quad(function, a, b, epsabs=1e-12)[0]/(b-a) for a, b in zip(edges[:-1], edges[1:], strict=True)])


def test_integrated_profile_and_derivatives_including_tails():
    edges = np.array([-14., -13., -.3, .6, 1.3, 9., 10.])
    center, sigma = .27, 1.12

    def gaussian(x):
        return np.exp(-.5*((x-center)/sigma)**2)

    values = gaussian_channels(edges, center, sigma)
    for value, integrand in zip(values, [gaussian, lambda x: gaussian(x)*(x-center)/sigma**2,
                                         lambda x: gaussian(x)*(x-center)**2/sigma**3], strict=True):
        np.testing.assert_allclose(value, integrate(edges, integrand), rtol=3e-13, atol=1e-38)


def test_shared_reference_spectra_match_joint_transform_and_independent_inverse():
    twin, _ = instrument()
    dataset, result = infer(twin)
    arrays = dataset.arrays
    response = np.array(arrays['response'])
    operator = np.kron([[1., 0., -1.], [0., 1., -1.]], response)
    raw = arrays['raw_observations']
    edges = np.array(arrays['edges_hz'])
    raw_sigma = np.array([1000./np.sqrt(row['exposure_s']*np.diff(edges)) for row in raw])
    np.testing.assert_allclose(raw_sigma, [r['channel_sigma_jy'] for r in raw])
    covariance = (operator * raw_sigma.ravel()**2) @ operator.T
    np.testing.assert_allclose(covariance, arrays['covariance_jy2'])
    assert covariance[0, 1] > 0 and covariance[0, len(response)] > 0
    y = np.array([row['channel_flux_jy'] for row in dataset.records]).ravel()
    np.testing.assert_allclose(y, operator @ np.array([r['channel_flux_jy'] for r in raw]).ravel())
    assert [row['time_s'] for row in dataset.records] == [row['usable_intervals_s'][0][0] for row in raw[:2]]
    factor = np.linalg.cholesky(covariance)
    # Parametrize the independent fit in MHz from 100 GHz so finite differences resolve the line.
    offsets = (edges - 100e9)/1e6
    mids = (offsets[1:] + offsets[:-1])/2

    def residual(theta):
        amplitude, center, width, intercept, slope = theta
        profile = integrate(offsets, lambda x: np.exp(-.5*((x-center)/width)**2))
        expected = response @ (amplitude*profile + intercept + slope*mids)
        return solve_triangular(factor, np.tile(expected, 2) - y, lower=True)

    expected = least_squares(residual, [25., 0., .1, 3., 0.], jac='3-point',
                             bounds=([-np.inf,-.5,.025,-np.inf,-np.inf], [np.inf,.5,.3,np.inf,np.inf]))
    scales = np.array([1., 1e6, 1e6, 1., 1.])
    observed = np.array(result.inference['estimate']) - [0., 100e9, 0., 0., 0.]
    np.testing.assert_allclose(observed / scales, expected.x, rtol=3e-5, atol=1e-6)
    expected_cov = np.linalg.inv(expected.jac.T @ expected.jac)
    np.testing.assert_allclose(result.inference['covariance']/np.outer(scales, scales), expected_cov, rtol=4e-4, atol=1e-7)
    assert result.inference['noise_rank'] == 44 and result.metrics['dof'] == 39


def test_duplicate_channels_carry_no_extra_information():
    twin, config = instrument()
    _, initial = infer(twin)
    spec = config['line_spectrum']
    spec['response'].append(list(spec['response'][0]))
    _, duplicated = infer(twin)
    assert duplicated.inference['noise_rank'] == initial.inference['noise_rank']
    np.testing.assert_allclose(duplicated.inference['formal_sigma'], initial.inference['formal_sigma'], rtol=1e-9)
    spec['response'] = spec['response'][:1]*2
    _, insufficient = infer(twin)
    assert insufficient.inference['status'] == 'RANK_DEFICIENT'
    assert insufficient.inference['estimate'] is None


def test_no_reference_or_incomplete_fit_publishes_no_formal_uncertainty():
    twin, config = instrument()
    config['line_spectrum']['fit']['max_evaluations'] = 1
    _, interrupted = infer(twin)
    assert interrupted.inference['status'] == 'NOT_CONVERGED' and interrupted.inference['covariance'] is None
    twin.executed_actions = [a for a in twin.executed_actions if a.goal_id != 'g2']
    dataset, absent = infer(twin)
    assert dataset.records == [] and absent.inference['status'] == 'NO_DATA'
    assert [e['reason'] for e in dataset.arrays['excluded']] == ['off_unavailable']*2


@pytest.mark.parametrize('invalid,code', [('memory','1151_SCIENCE_MEMORY_BUDGET'), ('rf','1304_SPECTRUM_BAND_INVALID'),
                                         ('shape','1306_SPECTRUM_GRID_INVALID'), ('response','1310_SPECTRUM_RESPONSE_INVALID')])
def test_invalid_spectrum(invalid, code):
    twin, config = instrument()
    spec = config['line_spectrum']
    if invalid == 'memory':
        config['memory_budget_bytes'] = 128
    elif invalid == 'rf':
        twin.schedule.snapshot.config['receiver_bands']['test-band']['rf_range_ghz'] = [99., 'unavailable']
    elif invalid == 'shape':
        spec['response'][0].pop()
    else:
        spec['response'][0][0] += .1
    with pytest.raises(PlannerError, match=code):
        infer(twin)
