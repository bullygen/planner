"""L4, только сценарий svlbi: комплексные visibility и image inference.

VisibilityObservationEngine использует исполненные КА–наземная станция baselines.
VisibilityScienceEngine восстанавливает заданное изображение; это не оценка ПВЗ
наземной антенной сети и не универсальная оценка всех инструментов spacecraft.
"""

import math

import numpy as np
from scipy.linalg import cholesky, solve_triangular
from scipy.interpolate import CubicHermiteSpline
from scipy.optimize import lsq_linear

from planner.runtime.engines.implementation import engine_spec
from planner.domain import ScienceEvaluation, SyntheticDataset
from planner.physics.instrumentation.instrument_bands import validate_frequency
from planner.physics.instrumentation.instrument_bands import validate_receiver_bands
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.science.spacecraft.coverage import masks
from planner.plugins.science.spacecraft.spacecraft_observations import programs
from planner.plugins.science.svlbi_image_metrics import image_fidelity
from planner.plugins.science.visibility.records import geometry_record, RECORD_SCHEMA, RECORD_UNITS
from planner.plugins.twin.spacecraft.radio.links import station_intervals
from planner.physics.astrometry.geometry import eop_values
from planner.physics.astrometry.geometry import source_coordinates
from planner.physics.statistics.statistics import covariance_matrix
from planner.physics.statistics.statistics import gaussian_sample


def baseline_noise_jy(sefd_a_jy, sefd_b_jy, bandwidth_hz, integration_s, efficiency):
    """NRAO baseline sensitivity: sqrt(SEFDa SEFDb)/(eta sqrt(2 B tau))."""
    values = (sefd_a_jy, sefd_b_jy, bandwidth_hz, integration_s, efficiency)
    if any(not math.isfinite(v) or v <= 0 for v in values) or efficiency > 1:
        raise PlannerError("SENSITIVITY_INPUT_INVALID", "Нужны положительные SEFD/B/tau и 0 < eta ≤ 1")
    return math.sqrt(sefd_a_jy * sefd_b_jy) / (efficiency * math.sqrt(2 * bandwidth_hz * integration_s))


def image_grid(model):
    """Pixels несут Jy интегрального потока; l,m — direction cosines относительно phase centre."""
    image = np.asarray(model["image_jy_per_pixel"], dtype=float)
    if image.ndim != 2 or min(image.shape) < 3 or not np.isfinite(image).all() or np.any(image < 0) or image.sum() <= 0:
        raise PlannerError("SKY_MODEL_INVALID", "Нужно конечное неотрицательное изображение с ненулевым flux")
    pixel = float(model["pixel_direction_cosine"])
    if not math.isfinite(pixel) or pixel <= 0 or image.size > model["max_dense_pixels"]:
        raise PlannerError("SKY_MODEL_INVALID", "Неверный pixel scale или превышен явный dense image budget")
    y, x = np.indices(image.shape)
    l, m = (x - (image.shape[1] - 1) / 2) * pixel, (y - (image.shape[0] - 1) / 2) * pixel
    if np.max(l*l + m*m) >= 1:
        raise PlannerError("SKY_MODEL_INVALID", "Изображение выходит за допустимые direction cosines")
    radius2 = l.ravel()**2 + m.ravel()**2
    directions = np.column_stack([l.ravel(), m.ravel(), -radius2 / (1 + np.sqrt(1 - radius2))])
    return image, directions


def fourier_operator(uvw_lambda, directions):
    """Measurement equation с w-term: V=Σ I_pixel exp[-2πi(ul+vm+w(n−1))]."""
    return np.exp(-2j * math.pi * np.asarray(uvw_lambda) @ np.asarray(directions).T)


def spectral_factors(model, frequency_hz):
    """Явная power-law модель Iν=Iν0(ν/ν0)^α по определению spectral index CASA.

α задаётся скаляром или картой. Модель не приписывается источнику автоматически;
без неё разные GP bands не объединяются в одно reference-frequency изображение.
"""
    reference, alpha = float(model["reference_frequency_hz"]), np.asarray(model["spectral_index"], dtype=float)
    shape = np.asarray(model["image_jy_per_pixel"]).shape
    frequency = np.asarray(frequency_hz, dtype=float)
    if not math.isfinite(reference) or reference <= 0 or not np.isfinite(alpha).all() or alpha.shape not in ((), shape):
        raise PlannerError("SPECTRUM_INVALID", "Нужны reference frequency и конечный spectral index либо его карта")
    if not np.isfinite(frequency).all() or np.any(frequency <= 0):
        raise PlannerError("SPECTRUM_INVALID", "Частоты должны быть конечными и положительными")
    values = (frequency[:, None] / reference) ** np.broadcast_to(alpha, shape).ravel()[None, :]
    if not np.isfinite(values).all():
        raise PlannerError("SPECTRUM_INVALID", "Спектральная модель переполняется в заданном диапазоне")
    return values


def averaged_operator(arrays, model):
    """Интегрировать measurement equation по времени и полосе Gauss–Legendre."""
    coordinates = np.asarray(arrays["uvw_quadrature_lambda"])
    frequencies = np.asarray(arrays["frequency_quadrature_hz"])
    weights = np.asarray(arrays["quadrature_weights"])
    result = np.zeros((len(coordinates), len(arrays["directions"])), dtype=complex)
    for column in range(coordinates.shape[1]):
        result += (fourier_operator(coordinates[:, column], arrays["directions"]) *
                   spectral_factors(model, frequencies[:, column]) * weights[:, column, None])
    return result


def validate_spectral_configuration(config, *, geometry_only=False):
    """Проверить все заданные научные полосы до image/visibility allocations."""
    receivers = validate_receiver_bands(config.get('receiver_bands'))
    bands = config.get('science', {}).get('bands')
    if not isinstance(bands, dict) or not bands:
        raise PlannerError('BAND_INVALID', 'Задайте непустой science.bands')
    for band, mode in bands.items():
        if (not isinstance(mode, dict) or not geometry_only and (
                type(mode.get('bandwidth_hz')) not in (int, float) or not mode['bandwidth_hz'] > 0)):
            raise PlannerError('BAND_INVALID', 'Нужна положительная полоса наблюдений', band=band)
        validate_frequency(receivers, band, mode.get('frequency_hz'), 0. if geometry_only else mode['bandwidth_hz'])


def observation_geometry(execution, model=None, *, geometry=None, artifact_store=None, project_id=None):
    """Общие execution masks: coherence-интервалы либо явная сетка geometry-only.

    Geometry задаёт частоту/середину интервала без изображения, SEFD, шумов и
    плотной covariance. Полная модель сохраняет прежнюю квадратуру time/band.
    """
    geometry_only = geometry is not None
    from planner.physics.antenna.antenna import visibility
    from planner.plugins.science.astrometry.ground_array import station_available, supports_band, validate_ground_array
    validate_ground_array(execution.schedule.scenario, require_sensitivity=not geometry_only)
    validate_spectral_configuration(execution.schedule.scenario.config, geometry_only=geometry_only)
    from planner.plugins.scheduler.spacecraft.observation_sequence import execution_dependencies, sequence_violations
    violations = sequence_violations(execution.schedule, geometry_only=geometry_only)
    if violations:
        raise PlannerError("SVLBI_SEQUENCE_INVALID", "Сначала исправьте обслуживание и калибровки расписания",
                           violations=[v.to_dict() for v in violations])
    executed, _ = execution_dependencies(execution.schedule, execution.executed_actions)
    losses = masks.execution_losses(execution)
    by_goal = {a.goal_id: a for a in executed}
    scenario, config = execution.schedule.scenario, execution.schedule.scenario.config
    science, eop = config["science"], eop_values(config)
    from planner.physics.astrometry.calibration import resolved_sources
    sources = resolved_sources(scenario)
    for source in sources.values():
        source_coordinates(source)
    rows = sorted([row for row in execution.telemetry if row.get("table") == "ephemeris"], key=lambda row: row["time_s"])
    if len(rows) < 2:
        raise PlannerError("TELEMETRY_MISSING", "Для visibility нужна непрерывная position/velocity телеметрия")
    times = np.array([r["time_s"] for r in rows])
    if not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
        raise PlannerError("TELEMETRY_INVALID", "Нужны уникальные упорядоченные моменты")
    positions = np.array([[r[f"coord_{axis}"] for axis in "xyz"] for r in rows]) * 1000.
    velocities = np.array([[r[f"vel_{axis}"] for axis in "xyz"] for r in rows]) * 1000.
    if not np.isfinite(positions).all() or not np.isfinite(velocities).all():
        raise PlannerError('TELEMETRY_INVALID', 'Положения и скорости L3 должны быть конечными')
    orbit = CubicHermiteSpline(times, positions, velocities, extrapolate=False)
    orders = [1, 1] if geometry_only else [science["time_quadrature_order"], science["frequency_quadrature_order"]]
    if any(type(order) is not int or not 1 <= order <= 16 for order in orders):
        raise PlannerError("QUADRATURE_INVALID", "Порядки квадратуры должны быть целыми от 1 до 16")
    tn, tw = np.polynomial.legendre.leggauss(orders[0])
    fn, fw = np.polynomial.legendre.leggauss(orders[1])
    weights = (tw[:, None] * fw[None, :] / 4).ravel()
    records, centers, coordinates, frequencies, sigmas, pending = [], [], [], [], [], []
    budget = {'max_visibilities': geometry['max_samples']} if geometry_only else science["dense_budget"]
    pixels = 0 if geometry_only else np.asarray(model["image_jy_per_pixel"]).size
    source_id = geometry['source_id'] if geometry_only else model['source_id']
    for action in executed:
        if action.kind != "science_scan" or action.target_id != source_id:
            continue
        if not times[0] <= action.start_s < action.get_end_s() <= times[-1]:
            raise PlannerError("TELEMETRY_MISSING", "Телеметрия не покрывает science interval")
        source = sources[action.target_id]
        calibration = by_goal.get(action.parameters.get("calibration_goal_id"))
        for station in config["stations"]:
            sid = station['station_id']
            if ('ground_station_ids' in action.parameters and sid not in action.parameters['ground_station_ids']
                    or calibration is not None and 'ground_station_ids' in calibration.parameters
                    and sid not in calibration.parameters['ground_station_ids']):
                continue
            if not station_available(station, action.start_s, action.get_end_s()) or not visibility(
                    source, station, scenario.epoch_utc, action.start_s, action.get_end_s(), eop,
                    step_s=config["geometry_step_s"], retain_samples=False)["visible"]:
                continue
            if calibration is not None and (not station_available(station, calibration.start_s, calibration.get_end_s()) or not visibility(
                    sources[calibration.target_id], station, scenario.epoch_utc, calibration.start_s, calibration.get_end_s(),
                    eop, step_s=config["geometry_step_s"], retain_samples=False)["visible"]):
                continue
            if calibration is not None and station_intervals(config, station['station_id'], calibration.start_s, calibration.get_end_s()) != [[calibration.start_s, calibration.get_end_s()]]:
                continue
            for band in action.parameters["bands"]:
                if not supports_band(station, band, require_sensitivity=not geometry_only):
                    continue
                if calibration is not None and not masks.complete(execution.schedule, calibration, band, losses=losses):
                    continue
                instrument = science["bands"][band]
                frequency = instrument["frequency_hz"]
                bandwidth = 0. if geometry_only else instrument["bandwidth_hz"]
                coherence = geometry['sample_interval_s'] if geometry_only else float(instrument["coherence_time_s"])
                if not math.isfinite(coherence) or coherence <= 0:
                    raise PlannerError("SENSITIVITY_INPUT_INVALID", "Coherence time должна быть положительной")
                intervals = masks.intersect([masks.usable_intervals(execution.schedule, action, band, losses=losses),
                    station_intervals(config, station['station_id'], action.start_s, action.get_end_s())])
                for begin, end in intervals:
                    count = math.ceil((end-begin) / coherence)
                    for part in range(count):
                        size = len(pending) + 1
                        if size > budget["max_visibilities"] or not geometry_only and (
                                size * pixels > budget["max_operator_elements"] or 4 * size**2 > budget["max_covariance_elements"]):
                            message = ("Превышен science.geometry.max_samples; измените шаг, бюджет или интервал анализа"
                                       if geometry_only else "Превышен явный бюджет dense GLS; уменьшите сессию или выберите другой science engine")
                            raise PlannerError("SCIENCE_MEMORY_BUDGET", message)
                        part_start = begin + part * (end-begin) / count
                        part_end = end if part + 1 == count else begin + (part+1) * (end-begin) / count
                        integration = part_end - part_start
                        mid = (part_start + part_end) / 2
                        tgrid, fgrid = mid + tn * integration / 2, frequency + fn * bandwidth / 2
                        sigma = None if geometry_only else baseline_noise_jy(science["spacecraft_sefd_jy"][band], station["sefd_jy"][band],
                                                                            bandwidth, integration, instrument["correlator_efficiency"])
                        pending.append((action, station, band, part_start, part_end, frequency, bandwidth,
                                        tgrid, fgrid, calibration, sigma))
    model_arrays = {'delay_model_provenance': None, 'delay_polynomials': {}}
    if pending:
        from planner.plugins.science.spacecraft.ariadna_orbit import AriadnaSpaceProgram
        actions, members = {}, {}
        for action, station, *_ in pending:
            actions[action.name] = action
            members.setdefault(action.name, set()).add(station['station_id'])
        program = AriadnaSpaceProgram(execution, list(actions.values()),
            station_members={key: sorted(value) for key, value in members.items()}, sources=sources,
            artifact_store=artifact_store, project_id=project_id)
        polynomials = program.calculate()
        model_arrays = {'delay_model_provenance': program.provenance, 'delay_polynomials': polynomials.stations}
        for action, station, band, begin, end, frequency, bandwidth, tgrid, fgrid, calibration, sigma in pending:
            mid, integration = (begin + end) / 2, end - begin
            baseline = program.baseline(polynomials, action.target_id, station['station_id'], mid)
            center = np.asarray([baseline[key] for key in ('u_s', 'v_s', 'w_s')]) * frequency
            sample_coordinates = []
            for moment in (() if geometry_only else tgrid):
                sample = program.baseline(polynomials, action.target_id, station['station_id'], float(moment))
                spatial = np.asarray([sample[key] for key in ('u_s', 'v_s', 'w_s')])
                sample_coordinates.extend((spatial * nu).tolist() for nu in fgrid)
            record = geometry_record(scenario=scenario, action=action, station=station, band=band,
                begin=begin, end=end, frequency=frequency, uvw=center, orbit=orbit,
                calibration=calibration, level='geometry_only' if geometry_only else 'visibility_and_image')
            record.update(delay_s=baseline['delay_s'], delay_model='ariadna')
            if not geometry_only:
                record.update(bandwidth_hz=bandwidth, coherent_integration_s=integration,
                              sigma_visibility=sigma, sigma_visibility_scope='thermal_per_quadrature')
                coordinates.append(sample_coordinates)
                frequencies.append(np.tile(fgrid, len(tgrid)))
                sigmas.append(sigma)
            records.append(record)
            centers.append(center)
    if geometry_only:
        return records, None, {**model_arrays, 'uvw_lambda': np.asarray(centers).tolist()}
    return records, sigmas, {**model_arrays, "uvw_lambda": np.asarray(centers).tolist(), "uvw_quadrature_lambda": np.asarray(coordinates).tolist(),
                            "frequency_quadrature_hz": np.asarray(frequencies).tolist(),
                            "quadrature_weights": np.broadcast_to(weights, (len(records), len(weights))).tolist()}


class VisibilityObservationEngine:
    """L4 использует реальные sampled SC positions из успешно исполненного L3."""

    SCENARIOS = ('svlbi',)
    IMPLEMENTATION_FILES = {"configuration_units": 'visibility/units.py', "observation_masks": 'spacecraft/coverage/masks.py',
                            'interval_coverage': '../../physics/data_transport/coverage.py',
                            'program_completion': 'spacecraft/spacecraft_observations/programs.py', 'program_labels': '../scheduler/spacecraft/program/labels.py',
                            'delay_input': 'astrometry/ariadna_cfx.py', 'delay_api': 'astrometry/ariadna.py',
                            'orbit_input': 'spacecraft/ariadna_orbit.py', 'orbit_sampling': '../../physics/astrometry/ariadna_sampling.py',
                            'records': 'visibility/records.py', 'record_schema': 'schemas/svlbi-observation-1.0.json',
                            "receiver_bands": '../../physics/instrumentation/instrument_bands.py',
                            "ground_array_contract": 'astrometry/ground_array.py',
                            'ariadna_inputs': 'astrometry/ariadna_inputs.py', 'scan_sequence': '../scheduler/spacecraft/observation_sequence.py',
                            'receiver_modes': '../twin/spacecraft/radio/receiver_modes.py',
                            'calibration_catalogue': '../../physics/astrometry/calibration.py',
                            'calibration_contract': '../scheduler/spacecraft/calibrations/interferometry.py',
                            "station_availability": '../twin/spacecraft/radio/links.py',
                            "ground_geometry": '../../physics/antenna/antenna.py', "horizon_mask": '../../physics/antenna/antenna_horizon.py'}

    observation_assessment = staticmethod(masks.data_assessment)

    def configuration_unit(self, path, scenario):
        """Единицы конфигурации visibility, без единиц ресурсной модели КА."""
        from planner.domain.data.parameter_units import matched_unit
        from planner.plugins.science.visibility.units import CONFIGURATION_UNITS
        return matched_unit(path, CONFIGURATION_UNITS)

    def __init__(self, *, artifact_store=None, project_id=None):
        self.artifact_store, self.project_id = artifact_store, project_id
        self.spec = engine_spec(type(self), "observation", "visibility", configuration_units=True, complex_visibilities=True, w_term=True,
                                observation_assessment=True, hardware_data_masks=True, fault_models=[*masks.KINDS, 'ground_station_unavailable'])

    def exposure_actions(self, schedule):
        """КРСДБ: science_scan источника sky_model; калибратор и сервис исключены."""
        source = schedule.scenario.config["science"]["sky_model"]["source_id"]
        return [a.name for a in schedule.actions if a.kind == "science_scan" and a.target_id == source]

    def generate(self, execution, seed=42):
        """Создать thermal/covariance noise; duty gaps и неуспешные scans не дают uv samples."""
        from planner.plugins.scheduler.spacecraft.program.labels import validate
        validate(execution.schedule.scenario, execution.schedule.goals.get_items())
        scenario, config = execution.schedule.scenario, execution.schedule.scenario.config
        from planner.plugins.science.astrometry.ground_array import validate_ground_array
        validate_ground_array(scenario)
        validate_spectral_configuration(config)
        science = config["science"]
        model = science["sky_model"]
        image, directions = image_grid(model)
        records, sigmas, geometry = observation_geometry(execution, model, artifact_store=self.artifact_store, project_id=self.project_id)
        selected = self.exposure_actions(execution.schedule)
        intervals = {}
        for action in execution.schedule.actions:
            if action.name in selected:
                intervals[action.name] = masks.intersect(
                    masks.union((r['start_s'], r['end_s']) for r in records if r['scan_id'] == action.name and r['band'] == band)
                    for band in action.parameters['bands'])
        requested = [g for g in execution.schedule.goals.get_items() if g.parameters.get('produces_observations')]
        # Одна sky_model не подтверждает программу других источников/режимов.
        # Частный L4 остаётся доступен, общая доля с неполным знаменателем — нет.
        completion = (programs.exposure_completion(execution.schedule, requested, intervals)
                      if all(g.kind == 'science_scan' and g.target_id == model['source_id'] for g in requested) else None)
        provenance = {"seed": seed, "engine": self.spec.clone(),
                      "delay_model": geometry.pop("delay_model_provenance"), 'records_schema': RECORD_SCHEMA,
                      'record_units': dict(RECORD_UNITS), 'complex_covariance_order': 'all_real_then_all_imag',
                      'ground_array': {'array_id': config['array_id'],
                                       'station_ids': [s['station_id'] for s in config['stations']],
                                       'input_mode': 'sandbox' if scenario.sandbox else 'declared_production_inputs'},
                      'observation_assessment': masks.assessment(execution.schedule, selected, intervals)}
        if not records:
            return SyntheticDataset(name=f"vis-{execution.name}", scenario=scenario.clone(),
                                    schedule_hash=schedule_hash(execution.schedule), records=[], provenance=provenance,
                                    arrays={'program_completion': completion},
                                    fidelity='visibility_and_image')
        geometry["directions"] = directions.tolist()
        operator = averaged_operator(geometry, model)
        truth_vis = operator @ image.ravel()
        size = len(records)
        covariance = np.diag(np.tile(np.square(sigmas), 2))
        calibration = science["calibration_covariance_jy2"]
        if calibration is not None:
            covariance += covariance_matrix(calibration, size=2 * size)
        elif not scenario.sandbox:
            raise PlannerError("CALIBRATION_MODEL_MISSING", "Production требует измеренный post-calibration covariance")
        covariance = covariance_matrix(covariance, positive_definite=True)
        noise = gaussian_sample(covariance, np.random.default_rng(seed))[0]
        observed = truth_vis + noise[:size] + 1j * noise[size:]
        for record, value, truth in zip(records, observed, truth_vis):
            record.update({"visibility_real": float(value.real), "visibility_imag": float(value.imag),
                           "truth_real_jy": float(truth.real), "truth_imag_jy": float(truth.imag)})
        return SyntheticDataset(name=f"vis-{execution.name}", scenario=scenario.clone(), schedule_hash=schedule_hash(execution.schedule), records=records,
                                arrays={**geometry, 'program_completion': completion,
                                        "covariance_jy2": covariance.tolist(), "truth_image": image.tolist(),
                                        "observed_real": observed.real.tolist(), "observed_imag": observed.imag.tolist()},
                                fidelity="visibility_and_image", provenance=provenance)


class VisibilityScienceEngine:
    """Положительное GLS image reconstruction; raw Fisher и prior публикуются отдельно."""

    SCENARIOS = ('svlbi',)
    IMPLEMENTATION_FILES = {"configuration_units": 'visibility/units.py', 'label_sources': 'label_sources.py',
                            'program_completion': 'spacecraft/spacecraft_observations/programs.py', 'program_labels': '../scheduler/spacecraft/program/labels.py',
                            'image_fidelity': 'svlbi_image_metrics.py',
                            "receiver_bands": '../../physics/instrumentation/instrument_bands.py',
                            "ground_array_contract": 'astrometry/ground_array.py'}

    def configuration_unit(self, path, scenario):
        """Явные единицы входной sky model и precision восстановления."""
        from planner.domain.data.parameter_units import matched_unit
        from planner.plugins.science.visibility.units import CONFIGURATION_UNITS
        return matched_unit(path, CONFIGURATION_UNITS)
    # L4 SVLBI: эти скалярные метрики безразмерны; fisher_image в inference имеет Jy^-2.
    METRIC_UNITS = {key: "1" for key in ("observations", "image_nrmse", "image_ssim", 'image_fidelity', 'image_peak_normalized_rmse',
                                        "image_normalized_correlation", "fisher_rank", "weighted_residual_chi2")}

    def __init__(self):
        self.spec = engine_spec(type(self), "science", "image", configuration_units=True, reconstruction=True, ssim=True, nrmse=True)

    def infer(self, data):
        """Training §20: качество восстановленного изображения отдельно от Fisher."""
        if data.fidelity == 'geometry_only':
            raise PlannerError('SCIENCE_PROFILE_MISMATCH', 'Для geometry_only выберите science=uv_beam')
        if not data.scenario.sandbox:
            from planner.plugins.science.astrometry.ground_array import validate_ground_array
            validate_ground_array(data.scenario)
            validate_spectral_configuration(data.scenario.config)
        from planner.plugins.science.label_sources import declare
        result = programs.attach(self._infer(data), data.arrays.get('program_completion'))
        return declare(result, data, producer='svlbi.visibility_gls', kind='validated_science_outcome',
                       overrides={key: 'fast_estimate' for key in programs.METRICS},
                       information=('fisher_image',), quality=('solver_message',),
                       information_metrics=('fisher_rank',),
                       quality_metrics=('image_nrmse', 'image_ssim', 'image_fidelity', 'image_peak_normalized_rmse', 'image_normalized_correlation',
                                        'weighted_residual_chi2', 'reconstruction_converged'))

    def _infer(self, data):
        """SSIM/NRMSE вычисляются по изображению; uv proxy не используется как elite score."""
        if not data.records:
            return ScienceEvaluation(name=f"image-{data.name}", metrics={"observations": 0, "identifiable": False},
                                     metric_units=dict(self.METRIC_UNITS),
                                     fidelity="visibility_and_image", applicability=["Нет успешно исполненных visibility measurements"])
        arrays, settings = data.arrays, data.scenario.config["science"]["reconstruction"]
        operator = averaged_operator(arrays, data.scenario.config["science"]["sky_model"])
        design = np.vstack([operator.real, operator.imag])
        observed = np.r_[arrays["observed_real"], arrays["observed_imag"]]
        covariance = covariance_matrix(arrays["covariance_jy2"], positive_definite=True)
        factor = cholesky(covariance, lower=True)
        whitened = solve_triangular(factor, design, lower=True)
        values = solve_triangular(factor, observed, lower=True)
        fisher = whitened.T @ whitened
        rank = int(np.linalg.matrix_rank(whitened))
        regularization = float(settings["ridge_precision_jy_minus2"])
        if not math.isfinite(regularization) or regularization < 0:
            raise PlannerError("INFERENCE_INVALID", "Precision prior должна быть неотрицательна")
        augmented = np.vstack([whitened, np.eye(design.shape[1]) * math.sqrt(regularization)])
        right = np.r_[values, np.zeros(design.shape[1])]
        solved = lsq_linear(augmented, right, bounds=(0, np.inf), tol=settings["tolerance"],
                            max_iter=settings["max_iterations"], method="trf")
        truth = np.asarray(arrays["truth_image"])
        reconstructed = solved.x.reshape(truth.shape)
        fidelity = image_fidelity(truth, reconstructed)
        norm_truth = np.linalg.norm(truth)
        norm_image = np.linalg.norm(reconstructed)
        correlation = float(np.sum(truth * reconstructed) / (norm_truth * norm_image)) if norm_image else None
        data_range = float(truth.max() - truth.min())
        window = min(7, min(truth.shape))
        window -= 1 - window % 2
        from skimage.metrics import normalized_root_mse, structural_similarity
        ssim = float(structural_similarity(truth, reconstructed, data_range=data_range, win_size=window)) if data_range > 0 else None
        # Dirty image/beam — adjoint при диагональных thermal weights, явно diagnostic.
        diagonal_weights = 1 / np.diag(covariance)[:len(operator)]
        dirty = np.real(operator.conj().T @ (diagonal_weights * (np.asarray(arrays["observed_real"]) + 1j * np.asarray(arrays["observed_imag"])))) / diagonal_weights.sum()
        beam = np.real(operator.conj().T @ diagonal_weights) / diagonal_weights.sum()
        return ScienceEvaluation(name=f"image-{data.name}", fidelity="visibility_and_image",
                                 metric_units=dict(self.METRIC_UNITS),
                                 metrics={"observations": len(data.records), "identifiable": rank == design.shape[1],
                                          "image_nrmse": float(normalized_root_mse(truth, reconstructed)), "image_ssim": ssim,
                                          'image_fidelity': fidelity['value'], 'image_peak_normalized_rmse': fidelity['inverse'],
                                          "image_normalized_correlation": correlation, "fisher_rank": rank,
                                          "reconstruction_converged": bool(solved.success),
                                          "weighted_residual_chi2": float(np.sum((whitened @ solved.x - values)**2))},
                                 inference={"reconstructed_image": reconstructed.tolist(), "truth_image": truth.tolist(),
                                            "dirty_image": dirty.reshape(truth.shape).tolist(), "dirty_beam": beam.reshape(truth.shape).tolist(),
                                            "fisher_image": fisher.tolist(), "ridge_precision_jy_minus2": regularization,
                                            'image_fidelity_definition': {'formula': 'max(reference)/RMS(reconstructed-reference)',
                                                'reference': 'Andrianov et al. 2020, Eq. (1)',
                                                'status': fidelity['status'], 'normalization': fidelity['normalization']},
                                            "solver_message": solved.message, "uv_lambda": np.asarray(arrays["uvw_lambda"])[:, :2].tolist()},
                                 applicability=["Заданный static sky и spectral-index map; эволюция Sgr A* не моделируется",
                                                "Время/полоса усредняются Gauss–Legendre; порядок квадратуры задан явно",
                                                "Положительный GLS с явным Gaussian ridge prior; это не GRMHD inference",
                                                "Post-calibration uncertainty задан входным covariance; sandbox допускает ideal calibration"],
                                 provenance={"engine": self.spec.clone()})
