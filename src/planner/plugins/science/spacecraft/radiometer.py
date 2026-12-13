"""Single Dish L4: measured fluxes, radiometer noise and full-covariance GLS.

Only executed usable exposure is admitted; optional ground scope additionally
requires actual L3 FIFO delivery. No priority/completion score enters the inverse
problem. The existing completion channel remains independently selectable.
"""

import math
from copy import deepcopy

import numpy as np

from planner.runtime.engines.implementation import engine_spec
from planner.domain import ScienceEvaluation, SyntheticDataset
from planner.errors import PlannerError, error_name
from planner.physics.statistics.linear_gaussian import linear_gaussian_estimate
from planner.physics.instrumentation.radiometry import radiometer_sigma
from planner.physics.statistics.statistics import gaussian_sample
from planner.plugins.science.spacecraft import radiometer_model as model
from planner.plugins.science.spacecraft.reduction import spectral_radiometer as spectral
from planner.plugins.science.spacecraft.reduction.reference_subtraction import subtract
from planner.plugins.science.label_sources import declare
from planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from planner.plugins.science.spacecraft.coverage.delivery import delivered_intervals
from planner.plugins.science.spacecraft.coverage.masks import assessment
from planner.plugins.science.spacecraft.coverage.masks import duration
from planner.plugins.science.spacecraft.coverage.masks import intersect
from planner.ports.execution.measurements import measured_engine_method
from planner.storage.local_project_store import digest

FILES = {"spectrum": "reduction/spectral_radiometer.py", "line_profile": "../../../physics/instrumentation/spectral_line.py",
         'schema_validation': '../../../ports/schema.py',
         "configuration": "radiometer_model.py", "reference_subtraction": "reduction/reference_subtraction.py", "schema": "schemas/single-dish-radiometry-1.0.json",
         "exposure": "spacecraft.py", "masks": "coverage/masks.py", "delivery": "coverage/delivery.py",
         "radiometry": '../../../physics/instrumentation/radiometry.py', "estimator": '../../../physics/statistics/linear_gaussian.py',
         "statistics": '../../../physics/statistics/statistics.py', "parameters": '../../parameters.py',
         "units": '../../../physics/units.py', 'fragment_coverage': '../../../physics/data_transport/coverage.py',
         "parameter_schema": '../../parameter-registry-1.0.schema.json', "labels": '../label_sources.py'}


def scalar_measurements(config, goals, rows, parameters, truth, excluded, unknown_parameters, seed):
    pairs = config.get('on_off_pairs', [])
    memory = model.require_memory(len(rows), max(len(parameters), len(pairs)), config)
    design = np.zeros((len(rows), len(parameters)))
    for index, row in enumerate(rows):
        design[index, row["parameter_index"]] = 1.
    covariance = model.additive_covariance(config["noise"], rows, config)
    covariance += np.diag([row["thermal_sigma_jy"]**2 for row in rows])
    expected = np.asarray([truth[row["parameter_index"]] for row in rows], dtype=float)
    observations = expected + gaussian_sample(covariance, np.random.default_rng(seed))[0] if rows else expected
    for row, value in zip(rows, observations, strict=True):
        row["flux_measurement_jy"] = float(value)
    arrays = {"schema_version": "linear-gaussian-measurements-1.0", "configuration_hash": digest(config),
        "design": design.tolist(), "measurements": observations.tolist(), "covariance": covariance.tolist(),
        "truth": truth, "parameter_names": [{"target_id": target, "band": band} for target, band in parameters],
        "parameter_scales": [1.] * len(parameters), "units": {"measurement": "Jy", "parameter": "Jy", "covariance": "Jy2"},
        "excluded": excluded, "unknown_parameters": unknown_parameters, "memory": memory}
    if pairs:
        rows, arrays = subtract(pairs, goals, rows, arrays, covariance)
    return rows, arrays


class RadiometerObservationEngine(SingleDishObservationEngine):
    """Синтетические измерения потока из подтверждённой пригодной экспозиции."""

    IMPLEMENTATION_FILES = FILES | SingleDishObservationEngine.IMPLEMENTATION_FILES

    def __init__(self):
        self.spec = engine_spec(type(self), "observation", "radiometer_observation", physical_source_model=True,
            observation_assessment=True, hardware_data_masks=True, fault_models=["scan_failed", "calibrator_unavailable",
            "target_unavailable", "ground_station_unavailable"], covariance=True, delivery_scope=True)

    @measured_engine_method("l4_synthetic_runs")
    def generate(self, twin, seed=42):
        config, registry = model.configuration(twin.schedule.scenario)
        exposure = super().generate(twin, seed=seed)
        actions = {action.name: action for action in twin.executed_actions}
        goals = {goal.name: goal for goal in twin.schedule.goals.get_items()}
        parameters = [(row["target_id"], row["band"]) for row in config["sources"]]
        source_parameters = {key: row["flux_parameter"] for key, row in zip(parameters, config["sources"], strict=True)}
        rows, excluded, truth = [], [], []
        unknown_parameters = []
        for key in parameters:
            try:
                value = registry.get(source_parameters[key]).require_value("Jy")
                if value < 0:
                    raise PlannerError("RADIOMETER_CONFIG_INVALID", "Поток источника не может быть отрицательным")
                truth.append(value)
            except PlannerError as error:
                if error.symbol not in {"PARAMETER_VALUE_UNKNOWN", "PARAMETER_SOURCE_UNKNOWN", "PARAMETER_NOT_FOUND"}:
                    raise
                truth.append(None)
                unknown_parameters.append({"target_id": key[0], "band": key[1], "reason": error.code})
        for record in exposure.records:
            action, goal = actions[record["observation_id"]], goals[record["goal_id"]]
            for band_record in record["bands"]:
                band, intervals = band_record["band"], deepcopy(band_record["intervals_s"])
                key = (action.target_id, band)
                entry = {"observation_id": action.name, "goal_id": action.goal_id, "target_id": action.target_id, "band": band}
                reason = None
                if key not in source_parameters or band not in config["receivers"]:
                    reason = "source_or_receiver_not_declared"
                elif truth[parameters.index(key)] is None:
                    reason = "source_parameter_unknown"
                elif not goal.parameters.get("partial_science_allowed", False) and record["science_completion"] < 1:
                    reason = "partial_data_disallowed_or_calibration_unavailable"
                if not reason and config["data_location"] == "ground":
                    delivered = delivered_intervals(twin, action, band)
                    if delivered is None:
                        reason = "delivery_lineage_unavailable"
                    else:
                        intervals = intersect((intervals, delivered))
                seconds = duration(intervals)
                if not reason and seconds <= 0:
                    reason = "no_usable_data_at_declared_location"
                if not reason and not goal.parameters.get("partial_science_allowed", False) and seconds < goal.duration_s:
                    reason = "partial_data_disallowed_at_declared_location"
                if reason:
                    excluded.append(entry | {"reason": reason})
                    continue
                try:
                    receiver = model.receiver_values(registry, config["receivers"][band])
                except PlannerError as error:
                    if error.symbol not in {"PARAMETER_VALUE_UNKNOWN", "PARAMETER_SOURCE_UNKNOWN", "PARAMETER_NOT_FOUND"}:
                        raise
                    excluded.append(entry | {"reason": error.code})
                    continue
                sigma = radiometer_sigma(**receiver, integration_s=seconds)
                rows.append(entry | {"exposure_s": seconds, "usable_intervals_s": intervals,
                    "thermal_sigma_jy": sigma, "parameter_index": parameters.index(key), "data_location": config["data_location"]})
        pairs = config.get("on_off_pairs", [])
        if 'line_spectrum' in config:
            rows, arrays = spectral.measure(config, registry, twin.schedule.scenario, goals, rows, parameters, truth, excluded, seed)
        else:
            rows, arrays = scalar_measurements(config, goals, rows, parameters, truth, excluded, unknown_parameters, seed)
        selected_ids = self.exposure_actions(twin.schedule)
        bands_by_goal = {}
        if pairs:
            for pair in pairs:
                bands_by_goal.setdefault(pair["on_goal"], []).append(pair["band"])
            selected_ids = [a.name for a in twin.schedule.actions if a.goal_id in bands_by_goal]
        by_action = {}
        for action in twin.executed_actions:
            bands = bands_by_goal.get(action.goal_id) or action.parameters.get("bands") or [None]
            by_action[action.name] = intersect(
                [interval for row in rows if row["observation_id"] == action.name and row["band"] == band
                 for interval in row["usable_intervals_s"]] for band in bands)
        usable = assessment(twin.schedule, selected_ids, by_action)
        if pairs:
            usable["exposure_definition"] = "on_exposure_with_usable_reference_in_all_paired_bands"
        if any(error_name(row["reason"]) in {"source_or_receiver_not_declared", "source_parameter_unknown", "delivery_lineage_unavailable",
                                 "PARAMETER_VALUE_UNKNOWN", "PARAMETER_SOURCE_UNKNOWN", "PARAMETER_NOT_FOUND"} for row in excluded):
            usable.update(success=None, availability="incomplete_model_or_delivery_evidence")
        return SyntheticDataset(name="radiometer-" + twin.name, scenario=twin.schedule.scenario.clone(),
            schedule_hash=exposure.schedule_hash, records=rows, arrays=arrays, fidelity="synthetic_radiometer",
            provenance={"engine": self.spec.clone(), "seed": seed, "twin_success": twin.success,
                "measurement_hash": digest({"records": rows, "arrays": arrays}), "parameter_registry_hash": registry.content_hash,
                "demonstration": registry.demonstration, "data_location": config["data_location"],
                "observation_assessment": usable,
                "model_scope": config["measurement_assumptions"], "hardware_certified": False})


class RadiometerScienceEngine:
    """Оценка постоянного потока и ковариации по всем пригодным измерениям."""

    SCENARIOS = ("spacecraft",)
    IMPLEMENTATION_FILES = FILES

    def __init__(self):
        self.spec = engine_spec(type(self), "science", "radiometer_gls", physical_information=True,
                                covariance=True, rank_diagnostics=True)

    def infer(self, dataset):
        config, registry = model.configuration(dataset.scenario)
        arrays = dataset.arrays
        if (arrays.get("schema_version") != (spectral.FORMAT if "line_spectrum" in config else "linear-gaussian-measurements-1.0")
                or arrays.get("configuration_hash") != digest(config)
                or dataset.provenance.get("parameter_registry_hash") != registry.content_hash
                or dataset.provenance.get("measurement_hash") != digest({"records": dataset.records, "arrays": arrays})):
            raise PlannerError("SCIENCE_DATA_CHANGED", "Измерения радиометра или их модель изменились")
        if "line_spectrum" in config:
            return spectral.infer(dataset, config, registry, self.spec)
        count, parameters = len(dataset.records), len(arrays["parameter_names"])
        model.require_memory(count, parameters, config)
        design = np.asarray(arrays["design"]).reshape((count, parameters))
        result = linear_gaussian_estimate(design, arrays["measurements"], arrays["covariance"],
            parameter_scales=arrays["parameter_scales"], rank_rtol=config["rank_rtol"])
        uncertainty, errors, snr = None, None, None
        if result["identifiable"]:
            uncertainty = np.sqrt(np.diag(result["covariance"]))
            errors = np.asarray(result["estimate"]) - np.asarray(arrays["truth"])
            with np.errstate(over="raise", divide="raise", invalid="raise"):
                try:
                    snr = np.abs(np.asarray(arrays["truth"])) / uncertainty
                except FloatingPointError as error:
                    raise PlannerError("SCIENCE_NUMERIC_INVALID", "SNR вне конечного численного диапазона") from error
        error_rms = math.hypot(*(float(value) / math.sqrt(len(errors)) for value in errors)) if errors is not None else None
        metrics = {"observations": count, "identifiable": result["identifiable"], "rank": result["rank"],
            "dof": result["dof"], "excluded_observations": len(arrays["excluded"]),
            "flux_rmse_jy": error_rms,
            "worst_flux_sigma_jy": float(np.max(uncertainty)) if uncertainty is not None else None,
            "minimum_expected_snr": float(np.min(snr)) if snr is not None else None,
            "chi_square": result["chi_square"], "reduced_chi_square": result["reduced_chi_square"]}
        units = {key: "Jy" if key in ("flux_rmse_jy", "worst_flux_sigma_jy") else "1" for key in metrics}
        inference = result | {"parameter_names": deepcopy(arrays["parameter_names"]), "truth": deepcopy(arrays["truth"]),
            "excluded": deepcopy(arrays["excluded"]), "unknown_parameters": deepcopy(arrays["unknown_parameters"]),
            "parameter_units": ["Jy"] * parameters, "covariance_unit": "Jy2", "fisher_unit": "1/Jy2",
            "flux_errors_jy": errors.tolist() if errors is not None else None,
            "formal_sigma_jy": uncertainty.tolist() if uncertainty is not None else None}
        if "observable" in arrays:
            inference["observable"] = arrays["observable"]
        value = ScienceEvaluation(name="science-" + dataset.name, metrics=metrics, metric_units=units,
            inference=inference, fidelity=dataset.fidelity,
            applicability=[config["measurement_assumptions"], "Full declared additive covariance; no implicit prior",
                "Formal sensitivity and one synthetic error realization are separate; ensembles are required for empirical RMSE",
                "Ground scope proves delivery by forecast end, not science-ready latency or hardware calibration"],
            provenance={"engine": self.spec.clone(), "schedule_hash": dataset.schedule_hash,
                "measurement_hash": dataset.provenance["measurement_hash"], "parameter_registry_hash": registry.content_hash,
                "demonstration": registry.demonstration, "data_location": config["data_location"],
                "validity_scope": "science_evaluated", "hardware_certified": False})
        return declare(value, dataset, producer="single_dish.radiometer_gls", kind="validated_science_outcome",
            information=("fisher", "covariance", "formal_sigma_jy"), information_kind="fast_estimate",
            quality=("estimate", "flux_errors_jy", "truth"),
            overrides={"worst_flux_sigma_jy": "fast_estimate", "minimum_expected_snr": "fast_estimate"})
