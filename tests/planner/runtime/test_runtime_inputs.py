"""Дополнительные данные L3 используют тот же MSB-вызов и сохраняют происхождение."""

import pytest
from msb_arch.errors import HandlerError

from tests.planner.runtime.test_functional_modules import action, planner_for
from planner.domain import DataProduct, ScheduleCandidate
from planner.integration import Module
from planner.plugins.scheduler.checker import check_schedule


def read_input(schedule, context):
    """Проверка интерфейса данных; не физическая модель."""
    return context.execution(
        success=True,
        executed_actions=schedule.actions,
        final_state={"value": context.inputs["runtime_inputs"]["environment"].data["value"]},
        fidelity="interface_test",
    )


def setup(function=read_input, enabled=True):
    module = Module("with-data", "L3", function, ("antennaarray",), runtime_inputs=enabled)
    planner, intent = planner_for([module])
    value = DataProduct(name="environment", format_id="test-input", data={"value": 3.0})
    planner.project.add_item(value)
    plan = check_schedule(
        ScheduleCandidate(
            name="checked", scenario=intent.scenario, goals=intent.goals, actions=[action(intent, 60.0)]
        ),
        dynamics=False,
    )
    return planner, plan


def test_named_inputs_are_passed_without_changing_registered_model():
    planner, plan = setup()
    result = planner.simulate(plan, inputs={"environment": "environment"})
    assert result.final_state == {"value": 3.0}
    assert result.provenance["runtime_inputs"]["environment"]["object_name"] == "environment"
    assert planner.registry.get("twin", "with-data").runtime_inputs == {}
    assert planner.project.get_item("environment").data == {"value": 3.0}


def test_model_may_not_modify_additional_input():
    def changing(schedule, context):
        context.inputs["runtime_inputs"]["environment"].data["value"] = 9.0
        return read_input(schedule, context)

    planner, plan = setup(changing)
    with pytest.raises(HandlerError, match="RUNTIME_INPUT_CHANGED"):
        planner.simulate(plan, inputs={"environment": "environment"})
    assert planner.project.get_item("environment").data == {"value": 3.0}


@pytest.mark.parametrize("inputs", [{"environment": 3}, [], {"": "environment"}])
def test_invalid_input_reference_fails_before_model(inputs):
    planner, plan = setup()
    with pytest.raises(HandlerError, match="RUNTIME_INPUTS_INVALID"):
        planner.simulate(plan, inputs=inputs)


def test_unannounced_inputs_are_not_silently_ignored():
    planner, plan = setup(enabled=False)
    with pytest.raises(HandlerError, match="RUNTIME_INPUTS_UNSUPPORTED"):
        planner.simulate(plan, inputs={"environment": "environment"})


def test_check_pins_additional_inputs_and_simulate_reuses_them():
    planner, plan = setup()
    checked = planner.check(plan, inputs={"environment": "environment"})
    assert checked.status == "FEASIBLE"
    assert planner.simulate(checked).final_state == {"value": 3.0}
    planner.project.get_item("environment").data["value"] = 4.0
    with pytest.raises(HandlerError, match="RUNTIME_INPUT_RECHECK_REQUIRED"):
        planner.simulate(checked)
    refreshed = planner.check(checked)
    assert planner.simulate(refreshed).final_state == {"value": 4.0}


def test_check_validates_the_scheduler_bound_to_the_actual_inputs(monkeypatch):
    planner, plan = setup()
    scheduler = planner.registry.resolve('scheduler', plan.scenario)
    bind = type(scheduler).with_twin

    def broken_binding(self, twin):
        return scheduler if twin.runtime_inputs else bind(self, twin)

    monkeypatch.setattr(type(scheduler), 'with_twin', broken_binding)
    with pytest.raises(HandlerError, match='SCHEDULER_BINDING_INVALID'):
        planner.check(plan, inputs={'environment': 'environment'})
