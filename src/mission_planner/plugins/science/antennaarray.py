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

import erfa
import numpy as np
from scipy.linalg import cho_factor, cho_solve

from mission_planner.app.registry import engine_spec
from mission_planner.ports.execution_measurements import measured_engine_method
from mission_planner.domain import ScienceEvaluation, SyntheticDataset
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.physics.atmosphere import clock_covariance, niell_wet, wet_covariance
from mission_planner.physics.geometry import C_M_S, az_el, eop_partials, eop_values, geometric_delay
from mission_planner.physics.statistics import covariance_matrix, gaussian_sample
from mission_planner.plugins.science.antenna_metrics import eop_information_curve
from mission_planner.plugins.science.antenna_metrics import observation_speed
from mission_planner.plugins.science.antenna_metrics import observation_target
from mission_planner.plugins.science.antenna_quality import METRIC_UNITS as QUALITY_UNITS
from mission_planner.plugins.science.antenna_quality import antenna_quality
from mission_planner.plugins.science.antenna_quality import coverage_configuration
from mission_planner.plugins.science.antenna_scope import observation_model_scope
from mission_planner.plugins.science.antenna_masks import failed_scan_mask
from mission_planner.plugins.science.antenna_progress import observation_progress


class EopObservationEngine:
    """Генератор измерений; фоновые ошибки не влияют на механический success flag."""

    SCENARIOS = ('antennaarray',)
    IMPLEMENTATION_FILES = {"configuration_units": 'eop_units.py', "metrics": 'antenna_metrics.py', "quality": 'antenna_quality.py', "model_scope": 'antenna_scope.py', "observation_masks": 'antenna_masks.py', "progress": 'antenna_progress.py', "execution_measurements": '../../ports/execution_measurements.py'}
    IMPLEMENTATION_PACKAGES = ("astropy-healpix",)

    def configuration_unit(self, path, scenario):
        """Единицы фоновых процессов и параметров модели задержек."""
        from mission_planner.plugins.science.eop_units import configuration_unit
        return configuration_unit(path, scenario)

    def __init__(self):
        self.spec = engine_spec(type(self), "observation", "eop", configuration_units=True, covariance=True,
                                scan_observation_masks=True,
                                fault_models=['scan_failure', 'rfi_degradation', 'clock_degradation', 'atmosphere_bad'])

    def exposure_actions(self, schedule):
        """ПВЗ: длительности сетевых science_scan, без slew/idle/settle."""
        from mission_planner.plugins.twin.antenna_execution import completed_history_actions
        return [a.name for a in [*completed_history_actions(schedule.scenario), *schedule.actions] if a.kind == "science_scan"]

    @measured_engine_method('l4_synthetic_runs')
    def generate(self, execution, seed=42):
        """Создать synthetic delays только для successful scan/baseline из L3."""
        scenario = execution.schedule.scenario
        config = scenario.config
        observation_target(config)  # Ошибку единицы обнаруживаем до выделения covariance.
        coverage_configuration(config)
        from mission_planner.physics.geometry import source_coordinates
        for source in config["sources"]:
            source_coordinates(source)
        sources = {s["source_id"]: s for s in config["sources"]}
        stations = {s["station_id"]: s for s in config["stations"]}
        station_ids = list(stations)
        nuisance = [f"clock_offset:{s}" for s in station_ids[1:]] + [f"clock_drift:{s}" for s in station_ids[1:]] + [f"zwd:{s}" for s in station_ids]
        scales = np.asarray(config["science"]["parameter_scales"], dtype=float)
        names = ["xp_rad", "yp_rad", "ut1_s", *nuisance]
        from mission_planner.plugins.science.antenna_memory import require_eop_memory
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
        if scales.shape != (len(names),) or np.any(scales <= 0):
            raise PlannerError("SCIENCE_PARAMETERS_INVALID", "Нужны масштабы всех EOP/nuisance параметров")
        eop = eop_values(config)
        records, rows, geometric, observation_times = [], [], [], []
        for action in execution.executed_actions:
            if action.name not in usable_exposure_ids:
                continue
            source = sources[action.target_id]
            time_s = action.start_s + action.duration_s / 2
            for left, right in itertools.combinations(action.resources, 2):
                a, b = stations[left], stations[right]
                row = np.zeros(len(names))
                row[:3] = eop_partials(source, a, b, scenario.epoch_utc, time_s, eop)
                for key, sign in ((left, -1), (right, 1)):
                    station = stations[key]
                    _, lat, _ = erfa.gc2gd(1, station["ecef_m"])
                    _, elevation = az_el(source, station, scenario.epoch_utc, time_s, eop)
                    if key != station_ids[0]:
                        row[names.index(f"clock_offset:{key}")] = sign
                        row[names.index(f"clock_drift:{key}")] = sign * time_s
                    row[names.index(f"zwd:{key}")] = sign * niell_wet(lat, math.radians(elevation)) / C_M_S
                geom = geometric_delay(source, a, b, scenario.epoch_utc, time_s, eop)
                records.append({"scan_id": action.name, "source_id": action.target_id, "station_a": left,
                                "station_b": right, "time_s": time_s, "scan_start_s": action.start_s,
                                "scan_end_s": action.get_end_s(), "geometric_delay_s": geom, "usable": True})
                rows.append(row * scales)
                geometric.append(geom)
                observation_times.append(time_s)
        count = len(rows)
        quality = antenna_quality(execution, records)
        progress = observation_progress(execution, records)
        provenance = {'seed': seed, 'engine': self.spec.clone(), 'memory_estimate': memory,
                      'model_scope': observation_model_scope(), 'observation_failures': failures}
        if not count:
            return SyntheticDataset(name=f"data-{execution.name}", scenario=scenario, schedule_hash=schedule_hash(execution.schedule),
                                    arrays={"empty": True, "speed_metrics": observation_speed(execution, records),
                                            "antenna_quality": quality, "observation_progress": progress}, records=[],
                                    fidelity='synthetic_geometric_vlbi', provenance=provenance)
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
        truth = np.asarray(config["science"]["true_parameter_offsets"], dtype=float) / scales
        if truth.shape != scales.shape:
            raise PlannerError("SCIENCE_PARAMETERS_INVALID", "Размерность truth не совпадает с параметрами")
        design = np.asarray(rows)
        noise = gaussian_sample(covariance, np.random.default_rng(seed))[0]
        residual = design @ truth + noise
        for index, record in enumerate(records):
            record["observed_delay_s"] = geometric[index] + float(residual[index])
            record["sigma_delay_s"] = float(np.sqrt(covariance[index, index]))
            record["partials"] = dict(zip(names[:3], (design[index] / scales)[:3].tolist()))
        return SyntheticDataset(name=f"data-{execution.name}", scenario=scenario,
                                schedule_hash=schedule_hash(execution.schedule), records=records,
                                arrays={"design": design.tolist(), "covariance": covariance.tolist(),
                                        "residual": residual.tolist(), "truth_scaled": truth.tolist(),
                                        "parameter_names": names, "parameter_scales": scales.tolist(),
                                        "noise_components": components, "speed_metrics": observation_speed(execution, records),
                                        "antenna_quality": quality, "observation_progress": progress},
                                fidelity="synthetic_geometric_vlbi", provenance=provenance)


class FisherScienceEngine:
    """GLS с явно заданным Gaussian prior и nuisance marginalization."""

    SCENARIOS = ('antennaarray',)
    IMPLEMENTATION_FILES = {"configuration_units": 'eop_units.py', "metrics": 'antenna_metrics.py', "quality": 'antenna_quality.py', "progress": 'antenna_progress.py', 'label_sources': 'label_sources.py'}
    IMPLEMENTATION_PACKAGES = ("astropy-healpix",)

    def configuration_unit(self, path, scenario):
        """Те же единицы физических EOP/nuisance входов, что у генератора."""
        from mission_planner.plugins.science.eop_units import configuration_unit
        return configuration_unit(path, scenario)
    # L4 antennaarray: scaled Fisher относится к явно заданным scales параметров.
    METRIC_UNITS = {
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
    }

    def __init__(self):
        self.spec = engine_spec(type(self), "science", "fisher", configuration_units=True, full_covariance=True,
                                compact_ensemble_inference=True)

    def evaluation_status(self, scenario, result):
        """L4 antennaarray: время достижения точности существует только при достижении порога."""
        requested = any(spec.get('source') == 'science' and
                        spec.get('metric') == 'time_to_eop_information_threshold_s'
                        for spec in scenario.config.get('objectives', []))
        if requested and result.provenance.get('eop_information_status') in {'not_reached', 'no_observations'}:
            return {'feasibility_reason': 'EOP_INFORMATION_THRESHOLD_NOT_REACHED',
                    'physical_execution_confirmed': True, 'science_objective_available': False}
        return {}

    def infer(self, data, *, retain_curve=True):
        """Training §20: full-covariance L4 и отдельные геометрические proxy."""
        from mission_planner.plugins.science.label_sources import declare
        return declare(self._infer(data, retain_curve=retain_curve), data,
                       producer='antennaarray.geometric_gls', kind='validated_science_outcome',
                       information=('fisher_effective_scaled', 'fisher_data_scaled', 'covariance', 'information_accumulation'),
                       quality=('estimate', 'residuals_s', 'truth', 'parameter_names'),
                       information_metrics=('fisher_eigenvalues', 'fisher_logdet_scaled', 'fisher_condition_number',
                                            'sigma_xp_rad', 'sigma_yp_rad', 'sigma_ut1_s'),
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
                                     "time_to_eop_information_threshold_s": information["time_to_threshold_s"]},
                                     metric_units=dict(self.METRIC_UNITS),
                                     inference={**progress, "antenna_quality": quality, "information_accumulation": information,
                                                "data_latency": {"status": "not_modeled"}},
                                     provenance={"eop_information_status": information["status"],
                                                 "model_scope": deepcopy(data.provenance.get("model_scope"))},
                                     fidelity=data.fidelity, applicability=["Нет пригодных научных задержек"])
        arrays = data.arrays
        design, residual = np.asarray(arrays["design"]), np.asarray(arrays["residual"])
        covariance = covariance_matrix(arrays["covariance"], positive_definite=True)
        noise_factor = cho_factor(covariance)
        information = eop_information_curve(data, noise_factor=noise_factor, retain_curve=retain_curve)
        speed = {**speed, "time_to_eop_information_threshold_s": information["time_to_threshold_s"]}
        fisher_data = design.T @ cho_solve(noise_factor, design)
        fisher = fisher_data.copy()
        prior = data.scenario.config["science"].get("prior_covariance_scaled")
        if prior is not None:
            prior = covariance_matrix(prior, size=design.shape[1], positive_definite=True)
            fisher += cho_solve(cho_factor(prior), np.eye(len(prior)))
        # Оценивать rank/conditioning в заданных dimensionless scales.
        eigenvalues = np.linalg.eigvalsh(fisher)
        if eigenvalues[0] <= max(eigenvalues[-1], 1e-300) * 1e-13:
            return ScienceEvaluation(name=f"science-{data.name}", metrics={**speed, "observations": len(residual), "identifiable": False,
                                     "fisher_eigenvalues": eigenvalues.tolist()}, fidelity=data.fidelity,
                                     metric_units=dict(self.METRIC_UNITS),
                                     inference={**progress, "antenna_quality": quality, "information_accumulation": information,
                                                "data_latency": {"status": "not_modeled"}},
                                     provenance={"eop_information_status": information["status"],
                                                 "model_scope": deepcopy(data.provenance.get("model_scope"))},
                                     applicability=["Параметры неидентифицируемы при заданной геометрии/prior"])
        posterior = cho_solve(cho_factor(fisher), np.eye(len(fisher)))
        estimate = posterior @ design.T @ cho_solve(noise_factor, residual)
        effective = fisher[:3, :3] - fisher[:3, 3:] @ np.linalg.solve(fisher[3:, 3:], fisher[3:, :3])
        scales = np.asarray(arrays["parameter_scales"])
        physical_covariance = posterior * scales[:, None] * scales[None, :]
        sign, logdet = np.linalg.slogdet(effective)
        return ScienceEvaluation(name=f"science-{data.name}", fidelity=data.fidelity,
                                 metric_units=dict(self.METRIC_UNITS),
                                 metrics={**speed, "observations": len(residual), "identifiable": True,
                                          "fisher_logdet_scaled": float(logdet) if sign > 0 else None,
                                          "fisher_condition_number": float(np.linalg.cond(effective)),
                                          "sigma_xp_rad": float(np.sqrt(physical_covariance[0, 0])),
                                          "sigma_yp_rad": float(np.sqrt(physical_covariance[1, 1])),
                                          "sigma_ut1_s": float(np.sqrt(physical_covariance[2, 2]))},
                                 inference={**progress, "antenna_quality": quality, "estimate": (estimate * scales).tolist(), "covariance": physical_covariance.tolist(),
                                            "fisher_effective_scaled": effective.tolist(), "fisher_data_scaled": fisher_data.tolist(),
                                            "residuals_s": (residual - design @ estimate).tolist(),
                                            "truth": (np.asarray(arrays["truth_scaled"]) * scales).tolist(),
                                            "parameter_names": arrays["parameter_names"],
                                            "information_accumulation": information,
                                            "data_latency": {"status": "not_modeled", "reason": "Модель транспорта и коррелятора не подключена"}},
                                 applicability=["Геометрическая задержка без полной релятивистской VLBI модели",
                                                "Не включены source structure, station tides и деформации антенн"],
                                 provenance={"engine": self.spec.clone(), "prior_explicit": prior is not None,
                                             "model_scope": deepcopy(data.provenance.get("model_scope")),
                                             "eop_information_status": information["status"]})
