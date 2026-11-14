"""Контракт единиц на малых скалярах; без SOAP, native поиска и реальных каталогов."""

import math
from types import SimpleNamespace as NS

from astropy import units as u
import numpy as np
import pytest

from mission_planner.domain import (Action, DynamicConstraintFeedback, EngineProfile, EngineSpec, ExperimentIntent, Goals,
    MissionProject, PlanEvaluation, ScenarioSnapshot, ScheduleCandidate, ScienceEvaluation, SyntheticDataset, TwinRunResult)
from mission_planner.domain.objectives import checked_evaluation, objective_units
from mission_planner.errors import PlannerError
from mission_planner.operations.workflow import Evaluate, objective_values
from mission_planner.physics.units import convert_value, converted_values, physical_unit
from mission_planner.plugins.outer.optimization.nsga import EvaluationCache
from mission_planner.plugins.outer.optimization.nsga import OuterOptimizer
from mission_planner.plugins.twin.uncertainty import _margins
from mission_planner.storage.local_project_store import atomic_json, digest


def objects(*, source="science", metric="duration", unit="min", **extra):
    """Один формальный интервал; физическая пригодность здесь не утверждается."""
    spec = dict(name="target", source=source, metric=metric, unit=unit, direction="min", **extra)
    scene = ScenarioSnapshot(frame="ICRF", name="units", scenario="antennaarray", epoch_utc="2020-01-01T00:00:00Z",
        horizon_s=600., time_quantum_s=1., profile=EngineProfile(twin="antenna", observation="eop", science="fisher", name="fixture"), config={"objectives": [spec]})
    action = Action(name="a", goal_id="g", kind="scan", target_id="source", start_s=0., duration_s=120.)
    plan = ScheduleCandidate(name="plan", scenario=scene, goals=Goals(name="goals"), actions=[action])
    twin = TwinRunResult(name="execution", schedule=plan.clone(), success=True, executed_actions=[action.clone()],
        telemetry=[{"charge": 2.}, {"charge": 1.}], telemetry_units={"charge": "A h"},
        feedback=DynamicConstraintFeedback(name="feedback"))
    science = ScienceEvaluation(name="science", metrics={"duration": 120.}, metric_units={"duration": "s"})
    return plan, science, twin


@pytest.mark.parametrize("value,source,target,expected", [
    (1., "Ah", "C", 3600.), (3600., "s", "h", 1.), (math.pi, "rad", "deg", 180.),
    (1024., "byte", "bit", 8192.), (.8, "1", "%", 80.), (24., "1/d", "1/h", 1.),
])
def test_known_unit_conversions(value, source, target, expected):
    assert convert_value(value, source, target, field="fixture") == pytest.approx(expected)


def test_telemetry_conversion_is_lazy_and_accepts_a_single_pass_stream():
    seen = []
    def values():
        for value in (60., 120., 180.):
            seen.append(value)
            yield value
    stream = converted_values(values(), "s", "min", field="duration")
    assert seen == []
    assert next(stream) == 1. and seen == [60.]
    assert max(stream) == 3. and seen == [60., 120., 180.]


@pytest.mark.parametrize("unit,code", [(None, "UNIT_MISSING"), ("", "UNIT_MISSING"),
    ("unknown_unit", "UNIT_INVALID"), ("-1 s", "UNIT_INVALID"), ("0 s", "UNIT_INVALID")])
def test_unknown_or_nonpositive_units_are_not_defaults(unit, code):
    with pytest.raises(PlannerError, match=code):
        physical_unit(unit)


@pytest.mark.parametrize("source,target", [("Ah", "J"), ("s", "m"), ("rad", "1")])
def test_other_plugins_global_equivalencies_cannot_relax_contract(source, target):
    with u.set_enabled_equivalencies(u.dimensionless_angles()):
        with pytest.raises(PlannerError, match="UNIT_INCOMPATIBLE"):
            convert_value(1., source, target, field="fixture")


def test_all_objective_sources_use_declared_units_without_changing_raw_data():
    plan, science, twin = objects()
    assert objective_values(plan, science, twin) == {"target": 2.}
    plan.scenario.config["objectives"] = [
        dict(name="charge", source="telemetry", metric="charge", reduction="min", direction="max", unit="C"),
        dict(name="exposure", source="execution", metric="completed_exposure_s", direction="max", unit="min"),
        dict(name="actions", source="execution", metric="completed_actions", direction="max", unit="1"),
        dict(name="confidence", source="robustness", metric="success_interval", bound="lower", direction="max", unit="%")]
    robust = {"success_interval": [.8, .9], "metric_units": {"success_interval": "1"}}
    values = objective_values(plan, science, twin, robust, observation=NS(exposure_actions=lambda _: ["a"]))
    assert values == {"charge": 3600., "exposure": 2., "actions": 1., "confidence": 80.}
    assert science.metrics["duration"] == 120. and twin.telemetry[1]["charge"] == 1.


@pytest.mark.parametrize("source,metric,unit,extra", [
    ("science", "duration", "s", {}), ("telemetry", "charge", "Ah", {"reduction": "min"}),
    ("robustness", "success_probability", "1", {})])
def test_missing_producer_unit_cannot_be_filled_from_objective(source, metric, unit, extra):
    plan, science, twin = objects(source=source, metric=metric, unit=unit, **extra)
    science.metric_units, twin.telemetry_units = {}, {}
    with pytest.raises(PlannerError, match="UNIT_MISSING"):
        objective_values(plan, science, twin, {"success_probability": .9})


@pytest.mark.parametrize("value", [float("nan"), float("inf"), True, "3", [3.]])
def test_invalid_samples_cannot_hide_in_telemetry_reduction(value):
    plan, science, twin = objects(source="telemetry", metric="charge", unit="Ah", reduction="min")
    twin.telemetry = [{"charge": 1.}, {"charge": value}]
    with pytest.raises(PlannerError, match="METRIC_VALUE_INVALID"):
        objective_values(plan, science, twin)


def test_absent_or_nonscalar_science_stays_unavailable():
    plan, science, twin = objects()
    science.metrics["duration"] = None
    with pytest.raises(PlannerError, match="OBJECTIVE_UNAVAILABLE"):
        objective_values(plan, science, twin)
    science.metrics["duration"] = [1., 2.]
    with pytest.raises(PlannerError, match="METRIC_VALUE_INVALID"):
        objective_values(plan, science, twin)


def test_preflight_rejects_units_and_duplicate_names_before_domain_work(tmp_path):
    plan, _, _ = objects(unit="unknown_unit")
    intent = ExperimentIntent(name="intent", scenario=plan.scenario, goals=plan.goals)
    operation = object.__new__(Evaluate)
    operation.planner = NS(schedule=lambda _: pytest.fail("L2 must not run"))
    with pytest.raises(PlannerError, match="UNIT_INVALID"):
        operation._evaluate_experimentintent(intent, {})
    with pytest.raises(PlannerError, match="UNIT_INVALID"):
        OuterOptimizer(version_provider=lambda: {}).optimize(intent, [], lambda _: pytest.fail("L1 evaluator"), tmp_path / "run")
    assert not (tmp_path / "run").exists()
    intent.scenario.config["objectives"][0]["unit"] = "s"
    intent.scenario.config["objectives"] *= 2
    with pytest.raises(PlannerError, match="OBJECTIVE_INVALID"):
        objective_units(intent.scenario)


def test_engineering_margins_convert_before_subtracting_bounds():
    _, _, twin = objects()
    specs = [{"name": "reserve", "field": "charge", "unit": "C", "lower": 1800., "upper": 9000.},
             {"name": "absent", "field": "temperature", "unit": "K", "lower": 0.}]
    assert _margins(twin, specs) == {"reserve": 1800., "absent": None}
    specs[0]["unit"] = "J"
    with pytest.raises(PlannerError, match="UNIT_INCOMPATIBLE"):
        _margins(twin, specs)


def test_units_survive_msb_and_normalization_does_not_copy_large_execution():
    plan, science, twin = objects()
    original = PlanEvaluation(name="result", schedule=plan, feasible=True, science=science, twin=twin,
                              objectives={"target": 120.}, objective_units={"target": "s"},
                              objective_uncertainty={"target": [60., 180.]})
    normalized = checked_evaluation(original, plan.scenario)
    assert normalized.objectives == {"target": 2.} and normalized.objective_units == {"target": "min"}
    assert normalized.twin is twin and normalized.science is science
    assert normalized.objective_uncertainty == {"target": [1., 3.]}
    assert original.objective_uncertainty == {"target": [60., 180.]}
    assert original.objectives == {"target": 120.} and original.objective_units == {"target": "s"}
    project = MissionProject(name="fixture")
    project.add_item(normalized)
    restored = MissionProject.from_dict(project.to_dict()).get_item("result")
    assert restored.to_dict() == normalized.to_dict()
    assert restored.science.metric_units["duration"] == "s"
    assert restored.twin.telemetry_units["charge"] == "A h"


def test_cache_checks_custom_evaluator_and_saved_unit_metadata(tmp_path):
    plan, science, twin = objects()
    intent = ExperimentIntent(name="intent", scenario=plan.scenario, goals=plan.goals)
    result = PlanEvaluation(name="result", schedule=plan, feasible=True, science=science, twin=twin,
                            objectives={"target": 120.}, objective_units={"target": "s"})
    cache, calls = EvaluationCache(tmp_path, versions={}), []
    def evaluate(_):
        calls.append(True)
        return result
    first, key = cache.evaluate(intent, evaluate)
    second, _ = cache.evaluate(intent, evaluate)
    assert first.objectives == second.objectives == {"target": 2.} and len(calls) == 1
    saved = first.to_dict() | {"objective_units": {}}
    atomic_json(tmp_path / f"{key}.json", {"evaluation": saved, "sha256": digest(saved)})
    with pytest.raises(PlannerError, match="UNIT_MISSING"):
        cache.evaluate(intent, evaluate)
    assert len(calls) == 1


def test_builtin_l3_units_are_scenario_specific(monkeypatch):
    from mission_planner.plugins.twin.antenna import antennaarray
    from mission_planner.plugins.twin.spacecraft.spacecraft_units import telemetry_units
    plan, _, _ = objects()
    plan.scenario.scenario = 'antennaarray'
    monkeypatch.setattr(antennaarray, "require_checked", lambda _: None)
    monkeypatch.setattr(antennaarray, "antenna_trace", lambda _, **kwargs: ([], [{"elevation_margin_deg": 10.}], {}, []))
    result = antennaarray.AntennaTwin().simulate_nominal(plan)
    assert result.telemetry_units["elevation_margin_deg"] == "deg"
    assert "battery_charge_ah" not in result.telemetry_units
    spacecraft = telemetry_units(6, {"shield_face_constraints": [{"name": "test"}]})
    assert spacecraft["rw_6"] == "N m s" and "rw_7" not in spacecraft
    assert spacecraft["shield_test_margin_deg"] == "deg"
    for unit in spacecraft.values():
        physical_unit(unit)


def test_eop_output_converts_true_parameter_units_and_empty_output_has_contract():
    from mission_planner.plugins.science.astrometry.antennaarray import FisherScienceEngine
    plan, _, twin = objects(metric="sigma_ut1_s", unit="ms")
    plan.scenario.config["science"] = {}
    data = SyntheticDataset(name="eop", scenario=plan.scenario, schedule_hash="fixture", records=[{}] * 3,
        arrays={"design": np.eye(3).tolist(), "residual": [0., 0., 0.], "covariance": np.eye(3).tolist(),
                "parameter_scales": [1e-8, 2e-8, .001], "truth_scaled": [0., 0., 0.],
                "parameter_names": ["xp", "yp", "ut1"]})
    science = FisherScienceEngine().infer(data)
    assert science.metric_units["sigma_ut1_s"] == "s"
    assert objective_values(plan, science, twin)["target"] == pytest.approx(1.)
    data.records = []
    empty = FisherScienceEngine().infer(data)
    assert empty.metric_units["observations"] == "1" and empty.metrics["observations"] == 0


def test_mission_l4_preserves_custom_child_metric_units():
    from mission_planner.plugins.science.spacecraft.spacecraft_mission import MissionScienceEngine
    plan, _, _ = objects()
    sd = SyntheticDataset(name="sd", scenario=plan.scenario, schedule_hash="fixture")
    svlbi = SyntheticDataset(name="svlbi", scenario=plan.scenario, schedule_hash="fixture")
    results = {"sd": ScienceEvaluation(name="sd", metrics={"exposure": 2.}, metric_units={"exposure": "h"}),
               "svlbi": ScienceEvaluation(name="svlbi", metrics={"custom": 3.}, metric_units={"custom": "Jy"})}
    registry = NS(resolve=lambda *_: NS(infer=lambda data: results[data.name]))
    data = SyntheticDataset(name="mission", scenario=plan.scenario, schedule_hash="fixture",
        arrays={"single_dish": sd.to_dict(), "svlbi_sessions": {"session": svlbi.to_dict()}})
    result = MissionScienceEngine(registry).infer(data)
    assert result.metric_units == {"exposure": "h", "svlbi:session:custom": "Jy"}
    assert result.metrics["svlbi:session:custom"] == 3.


def test_unit_error_is_not_counted_as_a_random_hardware_failure(monkeypatch):
    import mission_planner.plugins.twin.uncertainty as uncertainty
    plan, science, twin = objects(source="robustness", metric="success_probability", unit="%")
    # Здесь проверяется общий контракт единиц. У fixture нет антенной сети;
    # её обязательный отчёт доступности не должен подменять проверяемый путь.
    plan.scenario.scenario = twin.schedule.scenario.scenario = 'laboratory'
    plan.status = "FEASIBLE"
    monkeypatch.setattr(uncertainty, "require_checked", lambda _: None)
    monkeypatch.setattr(uncertainty, "fault_variant", lambda *args, **kwargs: plan)
    spec = NS(to_dict=lambda: {"fixture": True})
    from mission_planner.domain.plans import schedule_hash
    observation = NS(spec=EngineSpec(name='fixture', kind='observation', plugin_id='eop',
        plugin_version='1', implementation_digest='test'), exposure_actions=lambda _: ["a"],
        generate=lambda execution, seed: SyntheticDataset(name='units', scenario=execution.schedule.scenario.clone(),
            schedule_hash=schedule_hash(execution.schedule)))
    engines = {"twin": NS(spec=spec, simulate_nominal=lambda *args, **kwargs: twin), "observation": observation,
               "science": NS(spec=EngineSpec(name='fixture', kind='science', plugin_id='fisher',
                   plugin_version='1', implementation_digest='test'), infer=lambda _: science.clone())}
    registry = NS(resolve=lambda kind, _: engines[kind])
    config = {"seed": 1, "samples_per_stratum": 1,
              "margins": [{"name": "reserve", "field": "charge", "unit": "J", "lower": 0.}]}
    with pytest.raises(PlannerError, match="UNIT_INCOMPATIBLE"):
        uncertainty.assess_ensemble(plan, registry, config)
    config["margins"][0]["unit"] = "C"
    result = uncertainty.assess_ensemble(plan, registry, config)
    assert result["metric_units"]["success_probability"] == "1"
    assert objective_values(plan, science, twin, result)["target"] == 100.
    assert result["margin_quantiles"]["reserve"]["unit"] == "C"
    assert result["margin_quantiles"]["reserve"]["values"]["0.5"] == 3600.


def test_outer_front_and_resume_use_converted_evaluator_values(tmp_path):
    plan, _, _ = objects()
    plan.scenario.config["x"] = .5
    intent = ExperimentIntent(name="intent", scenario=plan.scenario, goals=plan.goals)
    calls = []
    def evaluate(candidate):
        calls.append(True)
        return PlanEvaluation(name="evaluation", schedule=plan, feasible=True,
            objectives={"target": 60. * candidate.scenario.config["x"]}, objective_units={"target": "s"})
    optimizer = OuterOptimizer(version_provider=lambda: {})
    variables = [{"kind": "config", "path": ["x"], "bounds": [.1, 1.]}]
    first = optimizer.optimize(intent, variables, evaluate, tmp_path, generations=1, population=4)
    assert first["objective_units"] == {"target": "min"}
    assert len(calls) == 4 and first["front"]
    assert all(.1 <= row["objectives"]["target"] <= 1. for row in first["front"])
    second = optimizer.optimize(intent, variables, evaluate, tmp_path, generations=1, population=4)
    assert second == first and len(calls) == 4


def test_pareto_axes_include_units(monkeypatch):
    from mission_planner.adapters.web.plots import Figure, render_plot
    seen = []
    monkeypatch.setattr(Figure, "savefig", lambda self, *args, **kwargs:
                        seen.append((self.axes[0].get_xlabel(), self.axes[0].get_ylabel())))
    render_plot(NS(results={"front": [{"objectives": {"exposure": 2., "charge": 3.}}],
                            "objective_units": {"exposure": "h", "charge": "A h"}}), "pareto")
    assert seen == [("exposure, h", "charge, A h")]
