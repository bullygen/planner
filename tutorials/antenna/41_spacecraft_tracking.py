"""Механическое сопровождение КА по результату SOAP; --run выполняет короткий опыт.

Учебная станция намеренно размещена в видимой области. Считается только
наведение и сопровождение: принятые байты, RF-бюджет и задержки не оцениваются.
"""

import argparse
import math
from pathlib import Path
from runpy import run_path

import erfa

from mission_planner.domain import (
    Action,
    EngineProfile,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    ScheduleCandidate,
    TimeWindow,
)
from mission_planner.physics.astrometry.geometry import earth_matrix, eop_values
from mission_planner.physics.astrometry.moving_target import TrajectoryDirection
from mission_planner.scenarios.astrometry.trajectories import trajectory_product
from mission_planner.scenarios.spacecraft.ephemerides import trajectory_from_execution


def make_ground_request(execution):
    """Создать явные учебные условия станции и фиксированное задание сопровождения."""
    original = execution.schedule.scenario
    trajectory = trajectory_from_execution(
        execution, max_gap_s=original.config["soap_payload"]["simulation"]["output_step"]
    )
    eop = eop_values(original.config)
    terrestrial = earth_matrix(original.epoch_utc, 0.0, *eop) @ trajectory.sample(0.0)[0]
    longitude = math.atan2(terrestrial[1], terrestrial[0]) - 0.4
    latitude = max(
        -1.2, min(1.2, math.atan2(terrestrial[2], math.hypot(terrestrial[0], terrestrial[1])) - 0.15)
    )
    station = {
        "station_id": "synthetic-ground",
        "ecef_m": erfa.gd2gc(1, longitude, latitude, 0.0).tolist(),
        "az_limits_deg": [-180.0, 540.0],
        "el_limits_deg": [5.0, 90.0],
        "min_elevation_deg": 10.0,
        "max_az_speed_deg_s": 10.0,
        "max_el_speed_deg_s": 10.0,
        "az_acceleration_deg_s2": 5.0,
        "el_acceleration_deg_s2": 5.0,
        "settle_s": 0.1,
        "visibility_numerics": {"angular_speed_bound_rad_s": 0.01},
        "provenance": {"kind": "synthetic; location constructed for this short example"},
    }
    direction = TrajectoryDirection(trajectory, station, original.epoch_utc, eop)
    station["initial_state"] = dict(zip(("az_deg", "el_deg"), direction(0.0), strict=True))
    scene = ScenarioSnapshot(
        name="ground-conditions",
        scenario="antennaarray",
        epoch_utc=original.epoch_utc,
        horizon_s=original.horizon_s,
        time_quantum_s=1.0,
        sandbox=True,
        profile=EngineProfile(name="ground", twin="antenna"),
        config={
            "stations": [station],
            "sources": [],
            "eop": dict(zip(("xp_rad", "yp_rad", "dut1_s"), eop, strict=True)),
            "minimum_stations_per_science_scan": 3,
            "scan_duration_range_s": [1.0, 3.0],
            "geometry_step_s": 0.5,
        },
    )
    goal = ObservationGoal(
        name="track-spacecraft",
        kind="receive",
        target_id="spacecraft-track",
        duration_s=2.0,
        resources=[station["station_id"]],
        windows=[TimeWindow(name="contact", start_s=3.0, end_s=5.0)],
    )
    goals = Goals(name="contacts")
    goals.add(goal)
    plan = ScheduleCandidate(
        name="ground-plan",
        scenario=scene,
        goals=goals,
        actions=[
            Action(
                name=goal.name,
                goal_id=goal.name,
                kind=goal.kind,
                target_id=goal.target_id,
                start_s=3.0,
                duration_s=2.0,
                resources=goal.resources,
            )
        ],
    )
    return plan, trajectory_product("spacecraft-trajectory", trajectory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run", action="store_true", help="Выполнить SOAP и затем проверить сопровождение станции"
    )
    args = parser.parse_args()
    if not args.run:
        print(
            "make_ground_request(execution) принимает сохранённый результат SOAP; --run запускает короткий пример"
        )
        return
    source = Path(__file__).resolve().parents[1] / "spacecraft/40_system_instrument.py"
    planner, system = run_path(str(source))["make_experiment"]()
    body = planner.run_task(system, task="evaluate_experiment_system", repair_limit=0).twin
    plan, trajectory = make_ground_request(body)
    planner.project.add_item(trajectory)
    checked = planner.check(plan, inputs={"spacecraft-track": trajectory.name})
    result = planner.simulate(checked)
    assert result.success, [v.to_dict() for v in result.feedback.violations]
    print(
        "Подтверждённое механическое сопровождение:",
        [(a.start_s, a.duration_s) for a in result.executed_actions],
    )
    print("Входы:", {key: value["object_name"] for key, value in result.provenance["runtime_inputs"].items()})
    print("Принятый объём данных не оценивался")


if __name__ == "__main__":
    main()
