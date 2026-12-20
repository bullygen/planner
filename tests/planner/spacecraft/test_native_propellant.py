"""L3 spacecraft/svlbi: native топливо, неизвестный хвост и защита от двойного учёта."""

import pytest

from planner.domain import Action, ScheduleCandidate
from planner.errors import PlannerError
from planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace
from tests.fixtures.spacecraft import demo_intent


def propulsion_plan():
    """Синтетический бак 2 kg, без научной нагрузки и без формулы расхода."""
    source = demo_intent(exposure_s=3., scan_count=1)
    config = source.snapshot.config
    config["resources"].update(initial_propellant_kg=2., propellant_reserve_kg=.5)
    config["soap_payload"]["control_systems"]["pulse_engines"] = {
        "count": 1, "parameters": [{"position": [1., 0., 0.],
            "effective_exhaust_velocity_body_m_s": [0., 2000., 0.],
            "propellant_mass_kg": 2., "max_thrust_n": 1.}]}
    return ScheduleCandidate(name="fuel", snapshot=source.snapshot, goals=source.goals, actions=[])


def samples(*points):
    """Публичный формат native telemetry, преобразованный адаптером SOAP."""
    return [{"table": "telemetry", "time_s": t, "propellant_used_kg": m} for t, m in points]


def test_native_fuel_controls_reserve_and_adds_its_time_edges():
    plan = propulsion_plan()
    errors, trace, final = spacecraft_resource_trace(plan, native_telemetry=samples((.5, .25), (plan.snapshot.horizon_s, 1.6)))
    assert final["propellant_kg"] == pytest.approx(.4)
    assert final["propellant_source"] == "soap_native"
    assert next(row for row in trace if row["time_s"] == .5)["propellant_kg"] == pytest.approx(1.75)
    assert "0950_PROPELLANT_RESERVE" in {error.code for error in errors}


def test_missing_native_tail_stays_unknown():
    plan = propulsion_plan()
    errors, trace, final = spacecraft_resource_trace(plan, native_telemetry=samples((1., .25)))
    assert next(row for row in trace if row["time_s"] == 1.)["propellant_kg"] == 1.75
    assert final["propellant_kg"] is None
    assert "0951_PROPELLANT_TELEMETRY_INVALID" in {error.code for error in errors}


@pytest.mark.parametrize("telemetry", [None, samples((0., .1)), samples((2., .2), (1., .3)),
    samples((1., .2), (2., .1)), samples((1., 3.)), samples((1., float("nan"))),
    [{"table": "telemetry", "propellant_used_kg": .1}], samples((1., "bad"))])
def test_invalid_native_history_never_becomes_zero_consumption(telemetry):
    errors, _, final = spacecraft_resource_trace(propulsion_plan(), native_telemetry=telemetry)
    assert final["propellant_kg"] is None
    assert "0951_PROPELLANT_TELEMETRY_INVALID" in {error.code for error in errors}


def test_native_initial_tank_and_manual_flow_cannot_conflict():
    plan = propulsion_plan()
    plan.snapshot.config["resources"]["initial_propellant_kg"] = 3.
    with pytest.raises(PlannerError, match="Ресурсный запас"):
        spacecraft_resource_trace(plan)
    plan.snapshot.config["resources"]["initial_propellant_kg"] = 2.
    plan.actions = [Action(name="dump", goal_id="dump", kind="momentum_dump", target_id="body", start_s=0., duration_s=1.,
        parameters={"soap": {"kind": "dump"}, "propellant_flow_kg_s": .1})]
    with pytest.raises(PlannerError, match="удалите ручной"):
        spacecraft_resource_trace(plan)


@pytest.mark.parametrize("count,duration", [(2, 1.), (1, 2.)])
def test_nonfinite_profile_balance_rejected(count, duration):
    from tests.planner.spacecraft.test_spacecraft_resource_contracts import schedule

    plan = schedule()
    plan.actions = [Action(name=str(i), goal_id=str(i), target_id="", kind="point", start_s=0.,
                           duration_s=duration, parameters={"propellant_flow_kg_s": 1e308}) for i in range(count)]
    emitted = []
    with pytest.raises(PlannerError, match="1037_RESOURCE_NUMERIC_INVALID"):
        spacecraft_resource_trace(plan, sample_sink=emitted.append)
    assert not emitted
