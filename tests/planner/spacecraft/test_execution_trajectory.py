"""Преобразование формата эфемериды; данные заданы вручную, SOAP здесь не запускается."""

import pytest

from planner.domain.simulation import SimulatorResultEnvelope
from planner.domain import (
    DynamicConstraintFeedback,
    EngineProfile,
    Goals,
    ModelSnapshot,
    ScheduleCandidate,
    TwinRunResult,
)
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.twin.spacecraft.ephemerides import trajectory_from_execution


def result():
    scene = ModelSnapshot(
        name="format",
        domain="spacecraft",
        epoch_utc="2026-01-01T00:00:00Z",
        horizon_s=2.0,
        time_quantum_s=1.0,
        profile=EngineProfile(name="format"),
        config={"orientation": {"frame": "geometric_ICRF"}},
    )
    plan = ScheduleCandidate(name="format-plan", snapshot=scene, goals=Goals(name="none"), status="FEASIBLE")
    plan.checked_hash = schedule_hash(plan)
    return TwinRunResult(
        name="format-only",
        schedule=plan,
        success=True,
        feedback=DynamicConstraintFeedback(name="format"),
        telemetry=[
            {
                "table": "ephemeris",
                "time_s": t,
                **{"coord_" + a: 1.0 + t for a in "xyz"},
                **{"vel_" + a: 1.0 for a in "xyz"},
            }
            for t in (0.0, 1.0, 2.0)
        ],
        telemetry_units={
            "time_s": "s",
            **{"coord_" + a: "km" for a in "xyz"},
            **{"vel_" + a: "km/s" for a in "xyz"},
        },
        provenance={"purpose": "interface_test_only", "soap_result": SimulatorResultEnvelope.from_native(
            {"ok": True, "status": "SUCCESS", "run_id": "trajectory"}, simulator="soap").to_dict()},
    )


def test_explicit_units_and_source_identity_are_preserved():
    value = result()
    trajectory = trajectory_from_execution(value, max_gap_s=1.0)
    assert trajectory.sample(1.0)[0].tolist() == [2000.0] * 3
    assert trajectory.sample(1.0)[1].tolist() == [1000.0] * 3
    assert trajectory.provenance["execution_name"] == value.name
    assert trajectory.provenance["schedule_hash"] == value.schedule.checked_hash


@pytest.mark.parametrize("failure", ["status", "unit", "missing_native", "gap"])
def test_incomplete_execution_or_units_do_not_create_an_assumed_orbit(failure):
    value = result()
    if failure == "status":
        value.success = False
    elif failure == "unit":
        value.telemetry_units.pop("vel_x")
    elif failure == "missing_native":
        value.provenance.pop("soap_result")
    else:
        value.telemetry.pop(1)
    code = '1569_TRAJECTORY_EXECUTION_REQUIRED|1573_TRAJECTORY_TELEMETRY_INVALID|1571_TRAJECTORY_INVALID'
    with pytest.raises(PlannerError, match=code):
        trajectory_from_execution(value, max_gap_s=1.0)
