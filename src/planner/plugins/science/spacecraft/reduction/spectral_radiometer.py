"""One receiver-frame window: channel integration, shared reference, and joint line fit."""
import math

import numpy as np
from scipy.optimize import least_squares

from planner.domain import ScienceEvaluation
from planner.errors import PlannerError
from planner.physics.instrumentation.spectral_line import gaussian_channels
from planner.physics.statistics.linear_gaussian import root_information
from planner.plugins.science.label_sources import declare
from planner.plugins.science.spacecraft import radiometer_model as model
from planner.plugins.science.spacecraft.reduction.reference_subtraction import pair_rows
from planner.ports.runtime_budget import check_budget
from planner.storage.local_project_store import digest

FORMAT = 'single-dish-channel-spectrum-1.0'
UNKNOWN = {'0868_PARAMETER_VALUE_UNKNOWN', '0865_PARAMETER_SOURCE_UNKNOWN', '0856_PARAMETER_NOT_FOUND'}


def _value(registry, name, unit):
    try:
        return registry.get(name).require_value(unit)
    except PlannerError as error:
        if error.code not in UNKNOWN:
            raise
        return None


def _window(spec, scenario, bandwidth):
    edges = np.asarray(spec['edges_hz'], dtype=float)
    size = len(edges)-1
    if (not np.isfinite(edges).all() or not np.all(np.diff(edges) > 0)
            or any(len(row) != size for row in spec['response'])):
        raise PlannerError('SPECTRUM_GRID_INVALID', 'Нужны возрастающие границы каналов и отклик на все каналы')
    response = np.asarray(spec['response'], dtype=float)
    if not np.allclose(response.sum(axis=1), 1., rtol=0, atol=1e-12):
        raise PlannerError('SPECTRUM_RESPONSE_INVALID', 'Каждая строка отклика должна сохранять постоянный поток')
    bands = scenario.config.get('receiver_bands')
    limits = bands.get(spec['band']) if isinstance(bands, dict) else None
    rf = limits.get('rf_range_ghz') if isinstance(limits, dict) else None
    receiver_width = limits.get('max_bandwidth_hz') if isinstance(limits, dict) else None
    span = edges[-1]-edges[0]
    if (not isinstance(rf, list) or len(rf) != 2
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in rf)
            or not rf[0] <= edges[0]/1e9 < edges[-1]/1e9 <= rf[1]
            or bandwidth is not None and span > bandwidth
            or receiver_width is not None and (type(receiver_width) not in (int, float)
                                              or not math.isfinite(receiver_width) or span > receiver_width)):
        raise PlannerError('SPECTRUM_BAND_INVALID', 'Частотное окно должно помещаться в RF-диапазон и полосу приёмника')
    fit = spec['fit']
    low, high = fit['sigma_bounds_hz']
    if not (low < fit['initial_sigma_hz'] < high and edges[0] < fit['initial_center_hz'] < edges[-1]):
        raise PlannerError('SPECTRUM_FIT_INVALID', 'Начальные частота и ширина должны лежать внутри области поиска')
    return edges, response


def measure(config, registry, scenario, goals, rows, parameters, truth, excluded, seed):
    spec = config['line_spectrum']
    band, target = spec['band'], spec['target_id']
    sources = {name for name, _ in parameters}
    if (any(b != band for _, b in parameters) or target not in sources or set(spec['slope_parameters']) != sources
            or any(p['band'] != band for p in config.get('on_off_pairs', []))):
        raise PlannerError('SPECTRUM_BAND_INVALID', 'Задайте одну полосу, источник линии и наклон континуума каждого направления')
    bandwidth = _value(registry, config['receivers'][band]['bandwidth'], 'Hz')
    profile = [_value(registry, spec[key], unit) for key, unit in (
        ('amplitude_parameter','Jy'), ('center_parameter','Hz'), ('sigma_parameter','Hz'))]
    if any(v is not None and v <= 0 for v in profile[1:]):
        raise PlannerError('SPECTRUM_PROFILE_INVALID', 'Частота и стандартное отклонение линии должны быть положительными')
    slopes = {name: _value(registry, key, 'Jy') for name, key in spec['slope_parameters'].items()}
    usable = []
    for row in rows:
        name = row['target_id']
        if slopes[name] is None or name == target and None in profile:
            excluded.append({'goal_id': row['goal_id'], 'observation_id': row['observation_id'], 'band': band,
                             'reason': 'source_parameter_unknown'})
        else:
            usable.append(row)
    if config.get('on_off_pairs'):
        groups, bindings, missing = pair_rows(config['on_off_pairs'], goals, usable, parameters)
    else:
        groups = [{'target_id': name, 'band': b} for name, b in parameters]
        bindings = [(i, None, row['parameter_index']) for i, row in enumerate(usable)]
        missing = []
    channels, outputs = len(spec['edges_hz'])-1, len(spec['response'])
    extras = 160 * (channels * (len(usable) + outputs) + len(usable)*len(bindings) + outputs**2)
    memory = model.require_memory(len(bindings)*outputs, 3+2*len(groups), config, extra_bytes=extras)
    edges, response = _window(spec, scenario, bandwidth)
    widths = np.diff(edges)
    origin = edges[0] + (edges[-1]-edges[0])/2
    offsets = ((edges[:-1]-origin) + widths/2)/(edges[-1]-edges[0])
    shape = None if None in profile else gaussian_channels(edges, profile[1], profile[2])[0]
    rng = np.random.default_rng(seed)
    raw, samples, noise_power = [], [], []
    for row in usable:
        check_budget()
        source = row['target_id']
        mean = truth[row['parameter_index']] + slopes[source]*offsets
        if source == target:
            mean = mean + profile[0]*shape
        if not np.isfinite(mean).all() or np.any(mean < 0):
            raise PlannerError('SPECTRUM_PROFILE_INVALID', 'Средний поток источника в канале должен быть конечным и неотрицательным')
        power = row['thermal_sigma_jy']**2 * bandwidth
        sigma = np.sqrt(power/widths)
        measured = mean + sigma*rng.standard_normal(channels)
        samples.append(measured)
        noise_power.append(power)
        raw.append({**row, 'channel_flux_jy': measured.tolist(), 'channel_sigma_jy': sigma.tolist()})

    operator = np.zeros((len(bindings), len(usable)))
    records = []
    for i, (on, off, group) in enumerate(bindings):
        row = usable[on]
        record = {key: row[key] for key in ('observation_id','goal_id','target_id','band','exposure_s','usable_intervals_s','data_location')}
        record['time_s'] = row['usable_intervals_s'][0][0]
        operator[i, on] = 1.
        if off is not None:
            ref = usable[off]
            operator[i, off] = -1.
            record.update(reference_observation_id=ref['observation_id'], reference_goal_id=ref['goal_id'],
                          reference_target_id=ref['target_id'], reference_exposure_s=ref['exposure_s'],
                          reference_usable_intervals_s=ref['usable_intervals_s'])
        record['parameter_index'] = group
        records.append(record)
    spectra = operator @ np.asarray(samples).reshape(len(usable), channels) @ response.T
    for row, values in zip(records, spectra, strict=True):
        row['channel_flux_jy'] = values.tolist()
    # Raw channel variances separate into exposure and rectangular channel width.
    integration_cov = (operator * np.asarray(noise_power)) @ operator.T
    channel_cov = (response / widths) @ response.T
    covariance = np.kron(integration_cov, channel_cov)
    return records, {'schema_version': FORMAT, 'configuration_hash': digest(config), 'frequency_frame': 'receiver',
        'edges_hz': edges.tolist(), 'response': response.tolist(), 'frequency_hz': (response @ (edges[:-1]+widths/2)).tolist(),
        'raw_observations': raw, 'integration_operator': operator.tolist(), 'groups': groups,
        'covariance_jy2': covariance.tolist(), 'covariance_order': 'observation_then_channel',
        'units': {'time_s': 's', 'exposure_s': 's', 'reference_exposure_s': 's', '/channel_flux_jy/*': 'Jy'},
        'excluded': [*excluded, *missing], 'memory': memory}


def _fit(records, arrays, spec, rank_rtol):
    edges = np.asarray(arrays['edges_hz'])
    span = edges[-1]-edges[0]
    origin = edges[0]+span/2
    x = (edges-origin)/span
    response = np.asarray(arrays['response'])
    midpoints = response @ ((x[:-1]+x[1:])/2)
    groups = arrays['groups']
    params = [{'name':'amplitude', 'unit':'Jy'}, {'name':'center', 'unit':'Hz'}, {'name':'sigma', 'unit':'Hz'}]
    for group in groups:
        params.extend([{**group, 'name':key, 'unit':'Jy'} for key in ('continuum', 'slope_per_window')])
    fit = spec['fit']
    scales = np.full(len(params), fit['flux_scale_jy'], dtype=float)
    scales[1:3] = span
    result = {'status':'NO_DATA', 'parameter_names':params, 'estimate':None, 'covariance':None, 'formal_sigma':None,
              'rank':0, 'noise_rank':0, 'dof':0, 'condition':None, 'chi_square':None, 'reduced_chi_square':None,
              'continuum_reference_hz':origin, 'continuum_span_hz':span}
    if not records:
        return result
    y = np.asarray([row['channel_flux_jy'] for row in records]).ravel()
    cov = np.asarray(arrays['covariance_jy2'])
    sd = np.sqrt(np.diag(cov))
    if not np.isfinite(sd).all() or np.any(sd <= 0):
        raise PlannerError('SPECTRUM_NOISE_INVALID', 'Каналы должны иметь конечные положительные дисперсии')
    ev, vectors = np.linalg.eigh(cov / sd[:,None] / sd[None,:])
    tolerance = np.finfo(float).eps * len(ev) * ev[-1]
    if ev[0] < -tolerance:
        raise PlannerError('SPECTRUM_NOISE_INVALID', 'Ковариация должна быть положительно полуопределена')
    keep = ev > tolerance
    whitener = (vectors[:,keep].T / np.sqrt(ev[keep])[:,None]) / sd[None,:]
    noise_rank = int(np.sum(keep))
    target = spec['target_id']
    sign = np.array([int(r['target_id']==target)-int(r.get('reference_target_id')==target) for r in records])
    baseline = np.zeros((len(y), 2*len(groups)))
    outputs = len(response)
    for i, row in enumerate(records):
        sl = slice(i*outputs, (i+1)*outputs)
        col = 2*row['parameter_index']
        baseline[sl,col] = 1.
        baseline[sl,col+1] = midpoints

    def line(center, sigma):
        shapes = gaussian_channels(x, center, sigma)
        return [np.outer(sign, response @ value).ravel() for value in shapes]

    def residual(theta):
        check_budget()
        signal = line(theta[1],theta[2])[0]
        return whitener @ ((theta[0]*signal + baseline @ theta[3:])*scales[0] - y)

    def jacobian(theta):
        shape, dc, ds = line(theta[1],theta[2])
        return whitener @ np.column_stack((shape, theta[0]*dc, theta[0]*ds, baseline)) * scales[0]

    center = (fit['initial_center_hz']-origin)/span
    width = fit['initial_sigma_hz']/span
    start_design = np.column_stack((line(center,width)[0], baseline))
    linear = np.linalg.lstsq(whitener @ start_design * scales[0], whitener @ y, rcond=rank_rtol)[0]
    theta = np.r_[linear[0], center, width, linear[1:]]
    low, high = np.full(len(theta), -np.inf), np.full(len(theta), np.inf)
    low[1:3] = [x[0],fit['sigma_bounds_hz'][0]/span]
    high[1:3] = [x[-1],fit['sigma_bounds_hz'][1]/span]
    fit_result = least_squares(residual, theta, jac=jacobian, bounds=(low, high), max_nfev=fit.get('max_evaluations'))
    rank, condition, uncertainty = root_information(fit_result.jac, rank_rtol=rank_rtol)
    dof = noise_rank-rank
    chi2 = float(fit_result.fun @ fit_result.fun)
    result.update(rank=rank, condition=condition, noise_rank=noise_rank, dof=dof, chi_square=chi2,
                  reduced_chi_square=chi2/dof if dof>0 else None, evaluations=int(fit_result.nfev))
    if not fit_result.success:
        return result | {'status':'NOT_CONVERGED'}
    if uncertainty is None:
        return result | {'status':'RANK_DEFICIENT'}
    if np.any(fit_result.active_mask):
        return result | {'status':'BOUNDARY'}
    estimate = fit_result.x*scales
    estimate[1] += origin
    uncertainty = uncertainty * scales[:,None] * scales[None,:]
    return result | {'status':'IDENTIFIABLE', 'estimate':estimate.tolist(), 'covariance':uncertainty.tolist(),
                     'formal_sigma':np.sqrt(np.diag(uncertainty)).tolist()}


def infer(dataset, config, registry, engine):
    arrays = dataset.arrays
    spec = config['line_spectrum']
    model.require_memory(len(dataset.records)*len(spec['response']), 3+2*len(arrays['groups']), config)
    fit = _fit(dataset.records, arrays, spec, config['rank_rtol'])
    errors = fit['formal_sigma']
    metrics = {'observations':len(dataset.records), 'spectral_bins':len(spec['response']), 'rank':fit['rank'],
               'identifiable':fit['status']=='IDENTIFIABLE', 'dof':fit['dof'], 'chi_square':fit['chi_square'],
               'line_amplitude_sigma_jy':errors[0] if errors else None, 'line_center_sigma_hz':errors[1] if errors else None,
               'line_width_sigma_hz':errors[2] if errors else None}
    units = {key:'1' for key in metrics}
    units.update(line_amplitude_sigma_jy='Jy', line_center_sigma_hz='Hz', line_width_sigma_hz='Hz')
    result = ScienceEvaluation(name='science-'+dataset.name, metrics=metrics, metric_units=units, inference=fit,
        fidelity=dataset.fidelity, applicability=[config['measurement_assumptions'], 'Local linearized covariance at fitted parameters',
            'Receiver-frame frequency; no Doppler correction or line detection probability'],
        provenance={'engine':engine.clone(), 'schedule_hash':dataset.schedule_hash, 'measurement_hash':dataset.provenance['measurement_hash'],
                    'parameter_registry_hash':registry.content_hash, 'demonstration':registry.demonstration,
                    'data_location':config['data_location'], 'validity_scope':'science_evaluated', 'hardware_certified':False})
    return declare(result, dataset, producer='single_dish.spectral_line_fit', kind='validated_science_outcome',
                   information=('covariance','formal_sigma'), quality=('estimate',), information_kind='fast_estimate',
                   overrides={k:'fast_estimate' for k in metrics if '_sigma_' in k})
