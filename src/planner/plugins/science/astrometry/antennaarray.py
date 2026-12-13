"""L4: синтетические baseline delays и GLS/Schur оценка ПВЗ.

Сценарий: только antennaarray. EopObservationEngine создаёт задержки сети;
FisherScienceEngine оценивает xp, yp, UT1 с nuisance clock/ZWD. Сам математический
Fisher универсален, но этот плагин содержит конкретный контракт ПВЗ, поэтому
он не назначается spacecraft или svlbi под видом универсального science engine.

Общий covariance сохраняет корреляции станционных clock/wet ошибок между
baselines и scans. Нельзя считать каждую задержку независимой, если она
содержит один и тот же station stochastic process.
"""

import itertools
import math
from copy import deepcopy
from typing import ClassVar

import erfa
import numpy as np
from scipy.linalg import cho_factor, cho_solve, cholesky, solve_triangular

from planner.runtime.engines.implementation import engine_spec
from planner.domain import ScienceEvaluation, SyntheticDataset
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.physics.astrometry.atmosphere import clock_covariance
from planner.physics.astrometry.atmosphere import niell_wet
from planner.physics.astrometry.atmosphere import wet_covariance
from planner.physics.astrometry.geometry import C_M_S
from planner.physics.astrometry.geometry import az_el
from planner.physics.astrometry.geometry import eop_values
from planner.physics.statistics.linear_gaussian import whitened_gaussian_estimate
from planner.physics.statistics.statistics import covariance_matrix
from planner.physics.statistics.statistics import gaussian_sample
from planner.plugins.science.astrometry.ariadna_eop import AriadnaEopProgram
from planner.plugins.science.antenna.antenna_masks import failed_scan_mask
from planner.plugins.science.antenna.antenna_metrics import eop_information_curve
from planner.plugins.science.antenna.antenna_metrics import eop_rank_cutoff
from planner.plugins.science.antenna.antenna_metrics import observation_speed
from planner.plugins.science.antenna.antenna_metrics import observation_target
from planner.plugins.science.antenna.antenna_progress import observation_progress
from planner.plugins.science.antenna.antenna_quality import METRIC_UNITS as QUALITY_UNITS
from planner.plugins.science.antenna.antenna_quality import antenna_quality
from planner.plugins.science.antenna.antenna_quality import coverage_configuration
from planner.plugins.science.antenna.antenna_scope import observation_model_scope
from planner.ports.execution.measurements import measured_engine_method


class EopObservationEngine:
    """Генератор измерений; фоновые ошибки не влияют на механический success flag."""

    SCENARIOS = ('antennaarray',)
    IMPLEMENTATION_FILES: ClassVar = {"configuration_units": 'metadata/eop_units.py', "metrics": '../antenna/antenna_metrics.py', "quality": '../antenna/antenna_quality.py', "model_scope": '../antenna/antenna_scope.py', "observation_masks": '../antenna/antenna_masks.py', "progress": '../antenna/antenna_progress.py', "execution_measurements": '../../../ports/execution/measurements.py', 'delay_api': 'ariadna.py', 'delay_program': 'ariadna_eop.py', 'delay_input': 'ariadna_cfx.py', 'pinned_inputs': 'ariadna_inputs.py', 'geometry': '../../../physics/astrometry/geometry.py', 'atmosphere': '../../../physics/astrometry/atmosphere.py'}
    IMPLEMENTATION_PACKAGES = ("astropy-healpix",)

    def configuration_unit(self, path, scenario):
        """Единицы фоновых процессов и параметров модели задержек."""
        from planner.plugins.science.astrometry.metadata.eop_units import configuration_unit
        return configuration_unit(path, scenario)

    def __init__(self, *, artifact_store=None, project_id=None):
        self.artifact_store, self.project_id = artifact_store, project_id
        self.spec = engine_spec(type(self), "observation", "eop", configuration_units=True, covariance=True,
                                world_model={"title": "Межстанционные задержки", "scope": "общая модель сети",
                                    "description": "Каждая пара приёмников совместного скана даёт одну задержку в секундах.",
                                    "provider_path": ["science", "delay_model", "engine"], "provider_label": "Расчёт задержек"},
                                scan_observation_masks=True,
                                fault_models=['scan_failure', 'rfi_degradation', 'clock_degradation', 'atmosphere_bad'])

    def exposure_actions(self, schedule):
        """ПВЗ: длительности сетевых science_scan, без slew/idle/settle."""
        from planner.plugins.twin.antenna.tracking.execution import completed_history_actions
        return [a.name for a in [*completed_history_actions(schedule.scenario), *schedule.actions] if a.kind == "science_scan"]

    @measured_engine_method('l4_synthetic_runs')
    def generate(self, execution, seed=42):
        """Создать synthetic delays только для successful scan/baseline из L3."""
        scenario = execution.schedule.scenario
        config = scenario.config
        science_config = config.get('science', {})
        if (not isinstance(science_config, dict) or not isinstance(science_config.get('delay_model'), dict) or
                science_config['delay_model'].get('engine') != 'ariadna'):
            raise PlannerError('DELAY_MODEL_REQUIRED', 'Для научных задержек требуется полная внешняя ARIADNA')
        if 'forward_model' in science_config:
            raise PlannerError('DELAY_MODEL_CONFIG_INVALID', 'Модель выбирается через science.delay_model')
        observation_target(config)  # Ошибку единицы обнаруживаем до выделения covariance.
        coverage_configuration(config)
        from planner.physics.astrometry.geometry import source_coordinates
        for source in config["sources"]:
            source_coordinates(source)
        sources = {s["source_id"]: s for s in config["sources"]}
        stations = {s["station_id"]: s for s in config["stations"]}
        station_ids = list(stations)
        nuisance = [f"clock_offset:{s}" for s in station_ids[1:]] + [f"clock_drift:{s}" for s in station_ids[1:]] + [f"zwd:{s}" for s in station_ids]
        scales = np.asarray(config["science"]["parameter_scales"], dtype=float)
        names = ["xp_rad", "yp_rad", "ut1_s", *nuisance]
        model = 'ariadna'
        physical_truth = np.asarray(config['science']['true_parameter_offsets'], dtype=float)
        if physical_truth.shape != (len(names),) or not np.isfinite(physical_truth).all():
            raise PlannerError('SCIENCE_PARAMETERS_INVALID', 'Нужны конечные true_parameter_offsets всех параметров')
        if np.any(physical_truth[3:] != 0):
            raise PlannerError('DELAY_MODEL_PARAMETER_UNSUPPORTED', 'Python API ARIADNA не задаёт произвольные clock/ZWD truth offsets')
        from planner.plugins.science.antenna.antenna_memory import require_eop_memory
        exposure_ids = set(self.exposure_actions(execution.schedule))
        failure_mask = failed_scan_mask(execution.schedule)
        usable_exposure_ids = exposure_ids - failure_mask.keys()
        failures = [{'scan_id': a.name, 'goal_id': a.goal_id, 'reason': failure_mask[a.name]}
                    for a in execution.executed_actions if a.name in failure_mask]
        participating = {key: 0 for key in station_ids}
        baseline_count = 0
        for action in execution.executed_actions:
            if action.name in usable_exposure_ids:
                count = len(action.resources)
                baseline_count += count * (count - 1) // 2
                for key in action.resources:
                    participating[key] += count - 1
        memory = require_eop_memory(baseline_count, participating.values(), len(names), config["science"])
        if scales.shape != (len(names),) or not np.isfinite(scales).all() or np.any(scales <= 0):
            raise PlannerError("SCIENCE_PARAMETERS_INVALID", "Нужны масштабы всех EOP/nuisance параметров")
        eop = eop_values(config)
        native_program = None
        if baseline_count:
            native_program = AriadnaEopProgram(scenario, [a for a in execution.executed_actions if a.name in usable_exposure_ids],
                                               artifact_store=self.artifact_store, project_id=self.project_id)
            reference_model = native_program.calculate()
            positive_models, negative_models = [], []
            for index, step in enumerate(native_program.steps):
                offsets = [0., 0., 0.]
                offsets[index] = step
                positive_models.append(native_program.calculate(offsets))
                offsets[index] = -step
                negative_models.append(native_program.calculate(offsets))
            truth_model = native_program.calculate(physical_truth[:3]) if np.any(physical_truth[:3]) else reference_model
        records, rows, reference_delays, observation_times = [], [], [], []
        for action in execution.executed_actions:
            if action.name not in usable_exposure_ids:
                continue
            source = sources[action.target_id]
            time_s = action.start_s + action.duration_s / 2
            for left, right in itertools.combinations(action.resources, 2):
                row = np.zeros(len(names))
                for index, step in enumerate(native_program.steps):
                    plus = native_program.delay(positive_models[index], action.target_id, left, right, time_s)
                    minus = native_program.delay(negative_models[index], action.target_id, left, right, time_s)
                    row[index] = (plus - minus) / (2 * step)
                for key, sign in ((left, -1), (right, 1)):
                    station = stations[key]
                    _, lat, _ = erfa.gc2gd(1, station["ecef_m"])
                    _, elevation = az_el(source, station, scenario.epoch_utc, time_s, eop)
                    if key != station_ids[0]:
                        row[names.index(f"clock_offset:{key}")] = sign
                        row[names.index(f"clock_drift:{key}")] = sign * time_s
                    row[names.index(f"zwd:{key}")] = sign * niell_wet(lat, math.radians(elevation)) / C_M_S
                reference_delay = native_program.delay(reference_model, action.target_id, left, right, time_s)
                records.append({"scan_id": action.name, "source_id": action.target_id, "station_a": left,
                                "station_b": right, "time_s": time_s, "scan_start_s": action.start_s,
                                "scan_end_s": action.get_end_s(), "reference_delay_s": reference_delay, "usable": True})
                rows.append(row * scales)
                reference_delays.append(reference_delay)
                observation_times.append(time_s)
        count = len(rows)
        quality = antenna_quality(execution, records)
        progress = observation_progress(execution, records)
        provenance = {'seed': seed, 'engine': self.spec.clone(), 'memory_estimate': memory,
                      'model_scope': observation_model_scope(model), 'observation_failures': failures,
                      'delay_model_calls': native_program.provenance if native_program else [],
                      'executed_cfx': native_program.cfx if native_program else None}
        if not count:
            return SyntheticDataset(name=f"data-{execution.name}", scenario=scenario, schedule_hash=schedule_hash(execution.schedule),
                                    arrays={"empty": True, "speed_metrics": observation_speed(execution, records),
                                            "antenna_quality": quality, "observation_progress": progress}, records=[],
                                    fidelity='synthetic_ariadna_vlbi', provenance=provenance)
        sigma = config["science"]["delay_sigma_ps"] * 1e-12
        if sigma <= 0:
            raise PlannerError("SCIENCE_PARAMETERS_INVALID", "Нужен положительный delay_sigma_ps")
        covariance = np.eye(count) * sigma**2
        components = {}
        # Один station process влияет на все baselines со знаками ±1.
        for key, station in stations.items():
            signs = np.array([(-1 if r["station_a"] == key else 1 if r["station_b"] == key else 0) for r in records])
            # Неучаствующие строки не входят в covariance и могут иметь отрицательную высоту.
            active = np.flatnonzero(signs)
            if len(active) == 0:
                continue
            coords = [az_el(sources[records[i]["source_id"]], station, scenario.epoch_utc, records[i]["time_s"], eop) for i in active]
            active_times = np.array(observation_times)[active]
            clock = clock_covariance(active_times, **station["clock_noise"])
            wet = wet_covariance(active_times, coords, **station["wet_turbulence"])
            _, latitude, _ = erfa.gc2gd(1, station["ecef_m"])
            mapping = np.array([niell_wet(latitude, math.radians(el)) / C_M_S for _, el in coords])
            block = clock + wet * mapping[:, None] * mapping[None, :]
            covariance[np.ix_(active, active)] += block * signs[active, None] * signs[None, active]
            if memory["retain_noise_components"]:
                components[key] = {"clock_covariance_s2": clock.tolist(), "zwd_covariance_m2": wet.tolist()}
            else:
                components[key] = {"retained": "diagonal_summary", "observation_indices": active.tolist(),
                    "clock_variance_s2": np.diag(clock).tolist(), "zwd_variance_m2": np.diag(wet).tolist()}
            del clock, wet, block
        covariance = covariance_matrix(covariance, positive_definite=True)
        truth = physical_truth / scales
        if truth.shape != scales.shape:
            raise PlannerError("SCIENCE_PARAMETERS_INVALID", "Размерность truth не совпадает с параметрами")
        design = np.asarray(rows)
        noise = gaussian_sample(covariance, np.random.default_rng(seed))[0]
        linearized = design @ truth
        expected = np.asarray([native_program.delay(truth_model, r['source_id'], r['station_a'], r['station_b'], r['time_s'])
                               - reference_delays[index] for index, r in enumerate(records)])
        residual = expected + noise
        for index, record in enumerate(records):
            record["observed_delay_s"] = reference_delays[index] + float(residual[index])
            record["sigma_delay_s"] = float(np.sqrt(covariance[index, index]))
            record['expected_delay_s'] = reference_delays[index] + float(expected[index])
            record['linearization_remainder_s'] = float(expected[index] - linearized[index])
            record["partials"] = dict(zip(names[:3], (design[index] / scales)[:3].tolist()))
        return SyntheticDataset(name=f"data-{execution.name}", scenario=scenario,
                                schedule_hash=schedule_hash(execution.schedule), records=records,
                                arrays={"design": design.tolist(), "covariance": covariance.tolist(),
                                        "residual": residual.tolist(), "truth_scaled": truth.tolist(),
                                        'expected_residual_s': expected.tolist(), 'forward_model': model,
                                        'linearization_remainder_s': (expected - linearized).tolist(),
                                        "parameter_names": names, "parameter_scales": scales.tolist(),
                                        "noise_components": components, "speed_metrics": observation_speed(execution, records),
                                        "antenna_quality": quality, "observation_progress": progress},
                                fidelity="synthetic_ariadna_vlbi", provenance=provenance)


class FisherScienceEngine:
    """GLS с явно заданным Gaussian prior и nuisance marginalization."""

    SCENARIOS = ('antennaarray',)
    IMPLEMENTATION_FILES: ClassVar = {"configuration_units": 'metadata/eop_units.py', "metrics": '../antenna/antenna_metrics.py', "quality": '../antenna/antenna_quality.py', "progress": '../antenna/antenna_progress.py', 'label_sources': '../label_sources.py', 'estimator': '../../../physics/statistics/linear_gaussian.py', 'covariance': '../../../physics/statistics/statistics.py'}
    IMPLEMENTATION_PACKAGES = ("astropy-healpix",)

    def configuration_unit(self, path, scenario):
        """Те же единицы физических EOP/nuisance входов, что у генератора."""
        from planner.plugins.science.astrometry.metadata.eop_units import configuration_unit
        return configuration_unit(path, scenario)
    # L4 antennaarray: scaled Fisher относится к явно заданным scales параметров.
    METRIC_UNITS: ClassVar = {
        **QUALITY_UNITS,
        "scans_total": "1", "physically_completed_scans": "1", "failed_scans": "1",
        "observations": "1", "fisher_logdet_scaled": "1", "fisher_condition_number": "1",
        "fisher_eigenvalues": "1", "sigma_xp_rad": "rad", "sigma_yp_rad": "rad", "sigma_ut1_s": "s",
        "successful_scans": "1", "successful_baseline_delays": "1",
        "successful_scans_per_day": "1/d", "successful_baseline_delays_per_day": "1/d",
        "observations_target_fraction": "1",
        "median_source_switch_interval_s": "s", "p90_source_switch_interval_s": "s",
        "mean_slew_time_s": "s", "science_duty_cycle": "1", "idle_fraction": "1",
        "time_to_eop_information_threshold_s": "s",
        'science_ready_time_s': 's',
        'identifiable': '1', 'data_rank': '1', 'posterior_rank': '1', 'data_identifiable': '1', 'posterior_identifiable': '1',
        'data_dof': '1', 'data_chi_square': '1', 'reduced_chi_square': '1',
        'sampling_sigma_xp_rad': 'rad', 'sampling_sigma_yp_rad': 'rad', 'sampling_sigma_ut1_s': 's',
        'error_xp_rad': 'rad', 'error_yp_rad': 'rad', 'error_ut1_s': 's',
    }

    def __init__(self):
        self.spec = engine_spec(type(self), "science", "fisher", configuration_units=True, full_covariance=True,
                                world_model={"title": "Оценка ПВЗ", "description":
                                    "По задержкам оцениваются поправки xp, yp (рад) и UT1 (с), параметры часов и атмосферы. "
                                    "Результат содержит оценку, ранг данных и неопределённости."},
                                compact_ensemble_inference=True)

    def evaluation_status(self, scenario, result):
        """L4 antennaarray: время достижения точности существует только при достижении порога."""
        requested = any(spec.get('source') == 'science' and
                        spec.get('metric') == 'time_to_eop_information_threshold_s'
                        for spec in scenario.config.get('objectives', []))
        if requested and result.provenance.get('eop_information_status') in {'not_reached', 'no_observations'}:
            return {'feasibility_reason': '0390_EOP_INFORMATION_THRESHOLD_NOT_REACHED',
                    'physical_execution_confirmed': True, 'science_objective_available': False}
        return {}

    def infer(self, data, *, retain_curve=True):
        """Training §20: full-covariance L4 и отдельные геометрические proxy."""
        from planner.plugins.science.label_sources import declare
        return declare(self._infer(data, retain_curve=retain_curve), data,
                       producer='antennaarray.eop_gls', kind='validated_science_outcome',
                       information=('fisher_effective_scaled', 'fisher_data_scaled', 'fisher_prior_scaled', 'covariance', 'sampling_covariance', 'information_accumulation'),
                       quality=('estimate', 'residuals_s', 'truth', 'parameter_names', 'estimate_errors'),
                       information_metrics=('fisher_eigenvalues', 'fisher_logdet_scaled', 'fisher_condition_number',
                                            'sigma_xp_rad', 'sigma_yp_rad', 'sigma_ut1_s'),
                       quality_metrics=('error_xp_rad', 'error_yp_rad', 'error_ut1_s'),
                       overrides={name: 'fast_estimate' for name in data.arrays.get('antenna_quality', {}).get('metrics', {})})

    def _infer(self, data, *, retain_curve=True):
        """GLS; ensemble может не сохранять кривые, не меняя метрики/порог/ошибки."""
        speed = data.arrays.get("speed_metrics", {})
        quality = data.arrays.get("antenna_quality", {})
        progress = {"observation_progress": data.arrays.get("observation_progress", {})} if retain_curve else {}
        speed = {**speed, **quality.get("metrics", {})}
        if not data.records:
            information = eop_information_curve(data, retain_curve=retain_curve)
            return ScienceEvaluation(name=f"science-{data.name}", metrics={**speed, "observations": 0, "identifiable": False,
                                     'data_rank': 0, 'posterior_rank': None, 'data_identifiable': False, 'posterior_identifiable': None,
                                     'science_ready_time_s': None,
                                     "time_to_eop_information_threshold_s": information["time_to_threshold_s"]},
                                     metric_units=dict(self.METRIC_UNITS),
                                     inference={**progress, "antenna_quality": quality, "information_accumulation": information,
                                                "data_latency": {"status": "not_modeled"}},
                                     provenance={"eop_information_status": information["status"],
                                                 "model_scope": deepcopy(data.provenance.get("model_scope"))},
                                     fidelity=data.fidelity, applicability=["Нет пригодных научных задержек"])
        arrays = data.arrays
        design, residual = np.asarray(arrays["design"], dtype=float), np.asarray(arrays["residual"], dtype=float)
        scales = np.asarray(arrays["parameter_scales"], dtype=float)
        if (design.ndim != 2 or design.shape[1] < 3 or len(data.records) != design.shape[0]
                or residual.shape != (design.shape[0],) or not np.isfinite(design).all() or not np.isfinite(residual).all()
                or scales.shape != (design.shape[1],) or not np.isfinite(scales).all() or np.any(scales <= 0)
                or any(not isinstance(name, str) or not name for name in arrays['parameter_names'])
                or len(arrays["parameter_names"]) != design.shape[1]
                or len(set(arrays["parameter_names"])) != design.shape[1]):
            raise PlannerError('SCIENCE_PARAMETERS_INVALID', 'Нужны согласованные записи, design и масштабы всех EOP/nuisance параметров')
        covariance = covariance_matrix(arrays["covariance"], size=len(data.records), positive_definite=True)
        factor = cholesky(covariance, lower=True)
        white_design = solve_triangular(factor, design, lower=True)
        white_residual = solve_triangular(factor, residual, lower=True)
        expected = arrays.get('expected_residual_s')
        if expected is not None:
            expected = np.asarray(expected, dtype=float)
            if expected.shape != residual.shape or not np.isfinite(expected).all():
                raise PlannerError('SCIENCE_PARAMETERS_INVALID', 'Неверный вектор ожидаемых задержек')
            expected = solve_triangular(factor, expected, lower=True)
        config = data.scenario.config["science"]
        cutoff = eop_rank_cutoff(config)
        solved = whitened_gaussian_estimate(white_design, white_residual,
            parameter_scales=np.ones(len(scales)), rank_rtol=math.sqrt(cutoff),
            prior_covariance=config.get('prior_covariance_scaled'), prior_precision=config.get('prior_precision_scaled'),
            prior_mean=config.get('prior_mean_scaled'), expected_measurements=expected)
        information = eop_information_curve(data, noise_factor=(factor, True), whitened_design=white_design, retain_curve=retain_curve)
        metrics = {**speed, "time_to_eop_information_threshold_s": information["time_to_threshold_s"],
            'science_ready_time_s': None,
            'observations': len(residual), 'identifiable': solved['identifiable'],
            'data_rank': solved['data_rank'], 'posterior_rank': solved['posterior_rank'],
            'data_identifiable': solved['data_identifiable'], 'posterior_identifiable': solved['identifiable'],
            'data_dof': solved['data_dof'], 'data_chi_square': solved['chi_square'],
            'reduced_chi_square': solved['reduced_chi_square']}
        inference = {**progress, 'antenna_quality': quality, 'information_accumulation': information,
            'parameter_names': arrays['parameter_names'], 'fisher_data_scaled': solved['fisher_data'],
            'fisher_prior_scaled': solved['fisher_prior'], 'data_rank': solved['data_rank'],
            'posterior_rank': solved['posterior_rank'], 'prior_rank': solved['prior_rank'], 'fisher_rank_rtol': cutoff,
            'data_condition_scaled': solved['data_condition_scaled'], 'posterior_condition_scaled': solved['condition_scaled'],
            'data_singular_values_scaled': solved['data_singular_values_scaled'], 'posterior_singular_values_scaled': solved['singular_values_scaled'],
            'parameter_scales': scales.tolist(), 'prior_mean_scaled': solved['prior_mean'],
            'prior_penalty': solved['prior_penalty'], 'status': solved['status'],
            'estimate': None, 'covariance': None, 'sampling_covariance': None, 'estimate_errors': None,
            'data_latency': {'status': 'not_modeled', 'reason': 'Модель транспорта и коррелятора не подключена'}}
        provenance = {'engine': self.spec.clone(), 'prior_explicit': solved['prior_explicit'],
            'prior_mean_defaulted_to_zero': solved['prior_used'] and config.get('prior_mean_scaled') is None,
            'model_scope': deepcopy(data.provenance.get('model_scope')), 'eop_information_status': information['status'],
            'identifiability_scope': 'declared inverse problem including an explicit prior; data rank reported separately',
            'covariance_scope': 'linearized Gaussian posterior' if solved['prior_used'] else 'linearized known-noise GLS',
            'sampling_covariance_scope': 'repeated data noise at fixed truth and fixed prior mean; excludes shrinkage bias'}
        provenance['expected_error_scope'] = ('declared forward mean including linearization remainder'
            if expected is not None else 'linearized mean assumption' if arrays.get('forward_model', 'linearized_control') == 'linearized_control'
            else 'not_available; forward expectation missing')
        applicability = [('Задержки и производные получены полной внешней ARIADNA; её входы и допущения сохранены генератором'
                          if arrays.get('forward_model') == 'ariadna' else
                          'Линейная модель определяется переданными измерениями и матрицей чувствительности'),
            'Структура источника и ошибки модели атмосферы не оцениваются этим линейным решателем',
            'Covariance относится к линеаризованной обратной задаче; независимый forward может давать дополнительное смещение',
            'Posterior sigma и условная sampling sigma различаются при prior; RMSE включает смещение']
        if not solved['data_identifiable'] and solved['prior_used']:
            applicability.append('Полный набор EOP/nuisance неидентифицируем по одним наблюдениям; конечная posterior covariance опирается на явно заданный prior')
        if not solved['identifiable']:
            spectrum = np.asarray(solved['singular_values_scaled'])**2
            metrics['fisher_eigenvalues'] = np.r_[np.zeros(len(scales) - len(spectrum)), np.sort(spectrum)].tolist()
            return ScienceEvaluation(name=f"science-{data.name}", fidelity=data.fidelity, metric_units=dict(self.METRIC_UNITS),
                metrics=metrics, inference=inference, provenance=provenance,
                applicability=[*applicability, 'Неидентифицируемо при объявленных данных/prior и численном допуске'])
        posterior = np.asarray(solved['covariance'])
        estimate = np.asarray(solved['estimate'])
        effective = cho_solve(cho_factor(posterior[:3, :3]), np.eye(3))
        physical_covariance = posterior * scales[:, None] * scales[None, :]
        sampling_covariance = np.asarray(solved['sampling_covariance']) * scales[:, None] * scales[None, :]
        truth = arrays.get('truth_scaled')
        errors = bias = None
        if truth is not None:
            truth = np.asarray(truth, dtype=float)
            if truth.shape != scales.shape or not np.isfinite(truth).all():
                raise PlannerError('SCIENCE_PARAMETERS_INVALID', 'Неверный truth; отсутствие задаётся null, а не фиктивными числами')
            errors = (estimate - truth) * scales
            if solved['expected_estimate'] is not None:
                bias = (np.asarray(solved['expected_estimate']) - truth) * scales
            elif arrays.get('forward_model', 'linearized_control') == 'linearized_control':
                centre = np.asarray(solved['prior_mean']) if solved['prior_used'] else np.zeros(len(scales))
                bias = ((np.eye(len(scales)) - np.asarray(solved['resolution_scaled'])) @ (centre - truth)) * scales
        sign, logdet = np.linalg.slogdet(effective)
        metrics.update(fisher_logdet_scaled=float(logdet) if sign > 0 else None,
                       fisher_condition_number=float(np.linalg.cond(effective)))
        for index, suffix in enumerate(('xp_rad', 'yp_rad', 'ut1_s')):
            metrics['sigma_' + suffix] = float(np.sqrt(physical_covariance[index, index]))
            metrics['sampling_sigma_' + suffix] = float(np.sqrt(sampling_covariance[index, index]))
            metrics['error_' + suffix] = float(errors[index]) if errors is not None else None
        inference.update(estimate=(estimate * scales).tolist(), covariance=physical_covariance.tolist(),
            sampling_covariance=sampling_covariance.tolist(), fisher_effective_scaled=effective.tolist(),
            residuals_s=(residual - design @ estimate).tolist(), truth=(truth * scales).tolist() if truth is not None else None,
            estimate_errors=errors.tolist() if errors is not None else None,
            expected_bias_given_truth=bias.tolist() if bias is not None else None,
            expected_mse_given_truth=(np.diag(sampling_covariance) + bias**2).tolist() if bias is not None else None)
        return ScienceEvaluation(name=f"science-{data.name}", fidelity=data.fidelity, metric_units=dict(self.METRIC_UNITS),
                                 metrics=metrics, inference=inference, applicability=applicability, provenance=provenance)
