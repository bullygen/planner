"""Механическое сопровождение КА по результату SOAP; --run выполняет короткий опыт.

Учебная станция намеренно размещена в видимой области. Считается только
наведение и сопровождение: принятые байты, RF-бюджет и задержки не оцениваются.
"""

import argparse
import math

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


from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.composition import compose_experiment
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.spacecraft.system_program import attach_observing_instrument


def make_observing_system():
    """Подготовить один носитель, приёмник и новое наблюдение без запуска SOAP."""
    source = demo_intent(exposure_s=3.0, scan_count=1)
    # От учебной фабрики нужны физические условия. Программа задаётся ниже
    # единственный раз через observations, без второй спрятанной demo-цели.
    source.goals = Goals(name="no-observation-program")
    target = source.scenario.config["sources"][0]
    target.update(mode="point", priority=1.0, scientific_value=1.0, urgency=0.0)
    contract = {
        "roll_rad": 0.0,
        "pointing_tolerance_rad": 1e-4,
        "partial_science_allowed": False,
        "instrument": {
            "name": "synthetic-receiver",
            "provenance": {"synthetic": True},
            "exclusive_resources": ["receiver"],
            "additional_power_w": 2.0,
            "bands": ["GP2"],
            "recording_streams": [
                {
                    "sample_rate_hz": 1000.0,
                    "bits_per_sample": 2,
                    "streams": 1,
                    "representation": "real",
                    "group_fractions": [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                }
            ],
        },
    }
    source = attach_observing_instrument(
        source,
        instrument_id="receiver",
        title="Учебный приёмник",
        position_m=[0.0, 0.0, 0.0],
        quaternion_wxyz=[1.0, 0.0, 0.0, 0.0],
        observation_contract=contract,
    )
    source.name = "spacecraft-conditions"
    project = MissionProject(name="mounted-instrument")
    project.add_item(source)
    system = compose_experiment(
        "observing-program",
        system_id="spacecraft-observatory",
        epoch_utc=source.scenario.epoch_utc,
        horizon_s=source.scenario.horizon_s,
        components=[
            {"id": "body", "title": "Учебный аппарат", "kind": "spacecraft", "roles": ["carrier"]},
            {"id": "receiver", "title": "Приёмник", "kind": "receiver", "roles": ["instrument"]},
            {"id": "target", "title": "Учебный источник", "kind": "sky_source", "roles": ["target"]},
        ],
        model_bindings=[
            {"component_id": "body", "input_ref": source.name, "object_id": "spacecraft"},
            {"component_id": "receiver", "input_ref": source.name, "object_id": "instrument:receiver"},
            {
                "component_id": "target",
                "input_ref": source.name,
                "object_id": "source:" + target["source_id"],
            },
        ],
        mounts=[
            {
                "instrument_id": "receiver",
                "carrier_id": "body",
                "position_m": [0.0, 0.0, 0.0],
                "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
            }
        ],
        observations=[
            {
                "id": "record-signal",
                "target_id": "target",
                "instrument_ids": ["receiver"],
                "window_s": [3.0, 5.0],
                "duration_s": 2.0,
            }
        ],
    )
    project.add_item(system)
    return MissionPlanner(project), system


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
    planner, system = make_observing_system()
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
