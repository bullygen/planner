"""L3 spacecraft/svlbi: короткий тепловой баланс и отказ до запуска SOAP."""

from copy import deepcopy

import pytest

from mission_planner.domain import ScheduleCandidate
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from mission_planner.plugins.twin.spacecraft.spacecraft_thermal import validate_thermal
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent


def plan():
    source = demo_intent(exposure_s=2., scan_count=1)
    source.scenario.horizon_s = 2.
    source.goals.get_items()[0].optional = True
    return check_schedule(ScheduleCandidate(name="thermal", scenario=source.scenario, goals=source.goals))


class NoNative:
    def run_sequence(self, *args, **kwargs):
        pytest.fail("Неверный тепловой вход не должен запускать SOAP")


@pytest.mark.parametrize("field,value", [
    ("emissivity", 1.1), ("emissivity", -0.1), ("emissivity", True),
    ("electrical_heat_fraction", -0.1), ("electrical_heat_fraction", 1.1),
    ("initial_temperature_k", 0.), ("sink_temperature_k", -1.),
    ("heat_capacity_j_k", 0.), ("radiator_area_m2", -1.),
    ("max_step_s", 0.), ("tolerance_k", 0.),
    ("min_temperature_k", 400.), ("max_temperature_k", -1.),
    ("electrical_heat_fraction", "1"), ("initial_temperature_k", None),
])
def test_invalid_thermal_input_is_rejected_before_soap(field, value):
    candidate = plan()
    candidate.scenario.config["resources"]["thermal"][field] = value
    candidate = check_schedule(candidate)
    with pytest.raises(PlannerError, match="THERMAL_INPUT_INVALID"):
        SoapTwin(simulator=NoNative()).simulate_nominal(candidate)
    with pytest.raises(PlannerError, match="THERMAL_INPUT_INVALID"):
        spacecraft_resource_trace(candidate)


@pytest.mark.parametrize("thermal", [{}, [], 1])
def test_incomplete_or_wrong_thermal_configuration(thermal):
    candidate = plan()
    candidate.scenario.config["resources"]["thermal"] = thermal
    with pytest.raises(PlannerError, match="THERMAL_INPUT_INVALID"):
        validate_thermal(candidate.scenario)


@pytest.mark.parametrize("field,value", [("external_heat_w", float("nan")), ("max_temperature_k", float("inf"))])
def test_nonfinite_values_are_rejected_by_both_resource_contract_and_plan_hash(field, value):
    candidate = plan()
    candidate.scenario.config["resources"]["thermal"][field] = value
    with pytest.raises(PlannerError, match="THERMAL_INPUT_INVALID"):
        spacecraft_resource_trace(candidate)
    # Нефинитный JSON не может получить checked_hash даже структурного плана.
    with pytest.raises(ValueError, match="JSON compliant"):
        check_schedule(candidate)


def test_absent_model_is_explicit_and_production_requires_inputs():
    candidate = plan()
    candidate.scenario.config["resources"].pop("thermal")
    assert validate_thermal(candidate.scenario) is None
    _, _, state = spacecraft_resource_trace(candidate)
    assert state["thermal_status"] == "not_modeled"
    candidate.scenario.sandbox = False
    with pytest.raises(PlannerError, match="PHYSICAL_INPUT_MISSING"):
        validate_thermal(candidate.scenario)


@pytest.mark.parametrize("initial", [199., 331.])
def test_initial_violation_is_preserved_with_actual_temperature(initial):
    candidate = plan()
    thermal = candidate.scenario.config["resources"]["thermal"]
    thermal["initial_temperature_k"] = initial
    original = deepcopy(thermal)
    assert validate_thermal(candidate.scenario) == original
    errors, _, state = spacecraft_resource_trace(candidate)
    error = next(e for e in errors if e.code == "TEMPERATURE_LIMIT" and e.time_range == [0., 0.])
    assert error.observed == initial and error.limit == [200., 330.]
    assert thermal == original and state["thermal_status"] == "lumped_unconfirmed_inputs"


def test_zero_radiation_and_signed_external_heat_obey_energy_balance():
    candidate = plan()
    resources = candidate.scenario.config["resources"]
    resources["thermal"].update(initial_temperature_k=300., heat_capacity_j_k=100., emissivity=0.,
                                radiator_area_m2=0., sink_temperature_k=0., electrical_heat_fraction=0.,
                                external_heat_w=-10.)
    errors, _, state = spacecraft_resource_trace(candidate)
    assert not errors
    assert state["temperature_k"] == pytest.approx(299.8)
