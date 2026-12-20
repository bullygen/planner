"""Размерности случайных входов/порогов: матрицы до 3×3, без физических прогонов."""

from copy import deepcopy
import math
from types import SimpleNamespace as NS

import numpy as np
import pytest

from planner.domain.data.parameter_units import configuration_unit, matched_unit, prepare_parameters
from planner.domain import EngineSpec, SyntheticDataset
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.physics.statistics.statistics import covariance_matrix
from planner.physics.statistics.statistics import gaussian_factor
from planner.physics.statistics.statistics import gaussian_sample
from planner.physics.units import physical_unit
from tests.planner.runtime.test_metric_units import objects


def parameter_fixture():
    """Два связанных непрерывных входа пользовательского установленного plugin."""
    plan, science, twin = objects()
    plan.scenario.scenario = 'laboratory'
    plan.scenario.config["instrument"] = {"duration": 120., "angle": math.pi}
    plugin = NS(configuration_unit=lambda path, scene:
                matched_unit(path, {"instrument.duration": "s", "instrument.angle": "rad"}))
    registry = NS(resolve=lambda kind, scene: plugin if kind == "twin" else NS(), application_plugins=lambda: ())
    configuration = {"seed": 42, "samples_per_stratum": 2, "parameters": [
        {"path": ["instrument", "duration"], "mean": 2., "unit": "min"},
        {"path": ["instrument", "angle"], "mean": 180., "unit": "deg"}],
        "parameter_covariance": [[.25, .5], [.5, 4.]]}
    return plan, registry, configuration


def test_full_covariance_and_mean_are_converted_without_mutating_configuration():
    plan, registry, config = parameter_fixture()
    original = deepcopy(config)
    parameters, covariance, transformations = prepare_parameters(config, plan.scenario, registry)
    assert [p["unit"] for p in parameters] == ["s", "rad"]
    np.testing.assert_allclose([p["mean"] for p in parameters], [120., math.pi])
    np.testing.assert_allclose(covariance, [[900., math.pi / 6], [math.pi / 6, 4 * (math.pi / 180)**2]])
    assert transformations[0] == {"path": ["instrument", "duration"], "input_unit": "min",
        "model_unit": "s", "scale": 60., "input_mean": 2., "model_mean": 120.}
    assert config == original
    # Смена представления того же распределения сохраняет пары случайных чисел.
    canonical = config | {"parameters": parameters, "parameter_covariance": covariance.tolist()}
    _, second, _ = prepare_parameters(canonical, plan.scenario, registry)
    np.testing.assert_allclose(gaussian_sample(covariance, np.random.default_rng(7), 3),
                               gaussian_sample(second, np.random.default_rng(7), 3), rtol=1e-14, atol=1e-14)


@pytest.mark.parametrize("matrix", [
    [[1e20, 0.], [0., -1e-20]],
    [[1e30, 0., 0.], [0., 1e-20, 2e-20], [0., 2e-20, 1e-20]],
    [[0., 1e-30], [1e-30, 1.]],
])
def test_large_variance_cannot_hide_invalid_small_covariance(matrix):
    with pytest.raises(PlannerError, match="COVARIANCE_INVALID"):
        covariance_matrix(matrix)
    with pytest.raises(PlannerError, match="COVARIANCE_INVALID"):
        gaussian_factor(matrix)


@pytest.mark.parametrize("matrix", [
    [[1e-30, 0.], [0., 1e20]], [[4., 6.], [6., 9.]], [[0., 0.], [0., 0.]],
    [[0., 0., 0.], [0., 1e-20, 1e-10], [0., 1e-10, 4.]],
])
def test_gaussian_factor_preserves_psd_and_cross_covariance(matrix):
    matrix = np.asarray(matrix)
    factor = gaussian_factor(matrix)
    np.testing.assert_allclose(factor @ factor.T, matrix, rtol=2e-14, atol=1e-35)
    assert np.isfinite(factor).all()


def test_positive_definite_check_does_not_compare_variances_in_different_units():
    covariance_matrix([[1e-30, 0.], [0., 1e20]], positive_definite=True)
    with pytest.raises(PlannerError, match="COVARIANCE_INVALID"):
        covariance_matrix([[1., 1.], [1., 1.]], positive_definite=True)


@pytest.mark.parametrize("change,code", [
    ({"unit": "kg"}, "1607_UNIT_INCOMPATIBLE"), ({"unit": "unknown"}, "1608_UNIT_INVALID"),
    ({"unit": None}, "1609_UNIT_MISSING"), ({"path": ["missing"]}, "0857_PARAMETER_PATH_INVALID"),
    ({"path": ["instrument", -1]}, "0857_PARAMETER_PATH_INVALID"),
])
def test_wrong_parameter_units_and_paths_are_configuration_errors(change, code):
    plan, registry, config = parameter_fixture()
    config["parameters"][0].update(change)
    with pytest.raises(PlannerError, match=code):
        prepare_parameters(config, plan.scenario, registry)


def test_duplicate_paths_and_undeclared_or_disagreeing_plugins_are_rejected():
    plan, registry, config = parameter_fixture()
    config["parameters"][1] = deepcopy(config["parameters"][0])
    with pytest.raises(PlannerError, match="PARAMETER_PATH_INVALID"):
        prepare_parameters(config, plan.scenario, registry)
    plan.scenario.config["instrument"]["unknown_s"] = 1.
    with pytest.raises(PlannerError, match="PARAMETER_UNIT_UNDECLARED"):
        configuration_unit(plan.scenario, registry, ["instrument", "unknown_s"])
    registry = NS(resolve=lambda kind, scene: NS(configuration_unit=lambda path, scene: "ms" if kind == "twin" else "s"))
    with pytest.raises(PlannerError, match="PARAMETER_UNIT_CONFLICT"):
        configuration_unit(plan.scenario, registry, ["instrument", "duration"])


def test_builtin_units_keep_scenarios_separate_and_cover_hardware_and_science():
    from planner.plugins.twin.antenna.antennaarray import AntennaTwin
    from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    from planner.plugins.science.astrometry.antennaarray import EopObservationEngine
    from planner.plugins.science.svlbi import VisibilityObservationEngine
    from planner.plugins.twin.antenna.antenna_units import CONFIGURATION_UNITS as antenna
    from planner.plugins.twin.spacecraft.telemetry.units import CONFIGURATION_UNITS as craft
    from planner.plugins.science.astrometry.metadata.eop_units import CONFIGURATION_UNITS as eop
    from planner.plugins.science.visibility.units import CONFIGURATION_UNITS as svlbi
    for mapping in (antenna, craft, eop, svlbi):
        for unit in mapping.values():
            physical_unit(unit)
    scene = NS(config={"stations": [{}, {}, {}]})
    assert AntennaTwin().configuration_unit(["stations", 0, "settle_s"], scene) == "s"
    assert AntennaTwin().configuration_unit(["resources", "battery", "capacity_ah"], scene) is None
    # Метод не требует конструктора или установки native SOAP.
    twin = object.__new__(SoapTwin)
    assert twin.configuration_unit(["soap_payload", "spacecraft", "state_vector", 3], scene) == "km/s"
    assert twin.configuration_unit(["resources", "battery", "capacity_ah"], scene) == "A h"
    assert twin.configuration_unit(["stations", 0, "settle_s"], scene) is None
    observer = EopObservationEngine()
    assert observer.configuration_unit(["science", "parameter_scales", 0], scene) == "rad"
    assert observer.configuration_unit(["science", "parameter_scales", 5], scene) == "1"
    assert observer.configuration_unit(["science", "parameter_scales", 7], scene) == "m"
    assert VisibilityObservationEngine().configuration_unit(["science", "sky_model", "image_jy_per_pixel", 0, 0], scene) == "Jy"


def test_formatter_parameter_targets_the_actual_power_model():
    from planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    from planner.plugins.twin.spacecraft.spacecraft_resources import FormatterComponentPowerModel
    plan, _, _ = objects()
    plan.scenario.config["resources"] = {"formatter": {"authoritative_mode_power_w": {"GP2": 600.}}}
    twin = object.__new__(SoapTwin)
    registry = NS(resolve=lambda kind, scene: twin if kind == "twin" else NS())
    config = {"parameters": [{"path": ["resources", "formatter", "authoritative_mode_power_w", "GP2"],
                              "mean": .6, "unit": "kW"}], "parameter_covariance": [[.0001]]}
    parameters, covariance, _ = prepare_parameters(config, plan.scenario, registry)
    assert parameters[0]["mean"] == 600. and covariance[0, 0] == 100.
    assert FormatterComponentPowerModel(plan.scenario.config["resources"]["formatter"]).power(["GP2"])["power_w"] == parameters[0]["mean"]


def ensemble_fixture(monkeypatch):
    """Полный статистический цикл с двумя заменителями физических моделей."""
    import planner.plugins.twin.uncertainty as module
    plan, science, twin = objects()
    plan.scenario.scenario = 'laboratory'
    plan.status = "FEASIBLE"
    plan.scenario.config["instrument"] = {"duration": 120., "angle": math.pi}
    science.metrics["duration"] = .002
    spec = NS(to_dict=lambda: {"fixture": True})
    executed, variants = [], []
    def variant(schedule, changes, **kwargs):
        variants.append(deepcopy(changes))
        return plan
    def simulate(*args, **kwargs):
        executed.append(True)
        twin.schedule = plan.clone()
        return twin
    engines = {
        "twin": NS(spec=spec, simulate_nominal=simulate,
            configuration_unit=lambda path, scene: matched_unit(path, {"instrument.duration": "s", "instrument.angle": "rad"})),
        "observation": NS(spec=EngineSpec(name='units', kind='observation', plugin_id='eop',
            plugin_version='1', implementation_digest='test'), exposure_actions=lambda _: ["a"],
            generate=lambda execution, seed: SyntheticDataset(name='units', scenario=execution.schedule.scenario.clone(),
                schedule_hash=schedule_hash(execution.schedule))),
        "science": NS(spec=EngineSpec(name='units', kind='science', plugin_id='fisher',
            plugin_version='1', implementation_digest='test'), infer=lambda _: science.clone()),
    }
    registry = NS(resolve=lambda kind, scene: engines[kind], application_plugins=lambda: ())
    monkeypatch.setattr(module, "require_checked", lambda _: None)
    monkeypatch.setattr(module, "fault_variant", variant)
    return plan, registry, science, executed, variants


def test_ensemble_converts_draws_once_and_records_units(monkeypatch):
    import planner.plugins.twin.uncertainty as module
    plan, registry, _, executed, variants = ensemble_fixture(monkeypatch)
    _, _, config = parameter_fixture()
    original_factor, factors = module.gaussian_factor, []
    def factored(value):
        factors.append(np.array(value))
        return original_factor(value)
    monkeypatch.setattr(module, "gaussian_factor", factored)
    result = module.assess_ensemble(plan, registry, config)
    assert len(factors) == 1 and len(executed) == len(variants) == 2
    assert result["sampling_protocol"]["scheme"] == "stratified_gaussian_units_v2"
    assert result["sampling_protocol"]["parameter_transform"][0]["model_unit"] == "s"
    seed = np.random.SeedSequence([42, 0, 0]).spawn(2)[0]
    expected = np.array([120., math.pi]) + np.random.default_rng(seed).standard_normal(2) @ original_factor(factors[0]).T
    np.testing.assert_allclose([change["value"] for change in variants[0]], expected)


def test_science_threshold_uses_declared_metric_units_and_missing_metric_is_failure(monkeypatch):
    from planner.plugins.twin.uncertainty import assess_ensemble
    plan, registry, science, executed, _ = ensemble_fixture(monkeypatch)
    config = {"seed": 42, "samples_per_stratum": 1,
        "science_requirements": [{"metric": "duration", "relation": "min", "threshold": 1., "unit": "ms"}]}
    assert assess_ensemble(plan, registry, config)["success_probability"] == 1.
    config["science_requirements"][0]["threshold"] = 3.
    result = assess_ensemble(plan, registry, config)
    assert result["success_probability"] == 0. and result["samples"][0]["execution_success"]
    science.metrics["duration"] = None
    assert assess_ensemble(plan, registry, config)["failure_mode_counts"] == {"1153_SCIENCE_METRIC_UNAVAILABLE": 1}
    assert len(executed) == 3


def test_bad_science_unit_is_not_a_sampled_hardware_failure(monkeypatch):
    from planner.plugins.twin.uncertainty import assess_ensemble
    plan, registry, _, executed, _ = ensemble_fixture(monkeypatch)
    config = {"seed": 42, "samples_per_stratum": 1,
        "science_requirements": [{"metric": "duration", "relation": "min", "threshold": 1., "unit": "kg"}]}
    with pytest.raises(PlannerError, match="UNIT_INCOMPATIBLE"):
        assess_ensemble(plan, registry, config)
    del config["science_requirements"][0]["unit"]
    with pytest.raises(PlannerError, match="UNIT_MISSING"):
        assess_ensemble(plan, registry, config)
    assert len(executed) == 1


def test_adaptive_parameter_rejection_precedes_nominal_f1(monkeypatch):
    import planner.runtime.fidelity as module
    plan, registry, config = parameter_fixture()
    config.pop("samples_per_stratum")
    config["parameters"][0]["unit"] = "kg"
    monkeypatch.setattr(module, "require_checked", lambda _: None)
    resolve = registry.resolve
    monkeypatch.setattr(registry, "resolve", lambda kind, scenario: pytest.fail("No structural execution") if kind == "scheduler" else resolve(kind, scenario))
    with pytest.raises(PlannerError, match="UNIT_INCOMPATIBLE"):
        module.assess_fidelity(plan, registry, config, {"stages": [{"tier": "F2", "samples_per_stratum": 1}]})


def test_workflow_rejects_bad_assessment_before_scheduling(monkeypatch):
    from msb_arch.errors import HandlerError
    from planner import MissionPlanner
    from planner.domain import MissionProject
    from tests.fixtures.antenna import demo_intent

    intent = demo_intent(scan_count=2)
    intent.scenario.config["robustness"] = {"configuration": {
        "seed": 42, "samples_per_stratum": 2, "parameter_covariance": [[0.25]],
        "parameters": [{"path": ["stations", 0, "settle_s"], "mean": 2., "unit": "kg"}],
    }}
    project = MissionProject(name="units")
    project.add_item(intent)
    planner = MissionPlanner(project)
    monkeypatch.setattr(planner, "schedule", lambda _: pytest.fail("L2 must not run"))
    with pytest.raises(HandlerError, match="1607_UNIT_INCOMPATIBLE"):
        planner.evaluate(intent)
    with pytest.raises(HandlerError, match="1607_UNIT_INCOMPATIBLE"):
        planner.optimize(intent, variables=[{"name": "duration"}])
