"""Механическое сопровождение КА по результату SOAP; --run выполняет короткий опыт.

Учебная станция намеренно размещена в видимой области. Считается только
наведение и сопровождение: принятые байты, RF-бюджет и задержки не оцениваются.
"""

import argparse
import math
import erfa
from planner.domain import (
    Action,
    EngineProfile,
    Goals,
    ObservationGoal,
    ModelSnapshot,
    ScheduleCandidate,
)
from planner.physics.astrometry.geometry import earth_matrix, eop_values
from planner.physics.astrometry.moving_target import TrajectoryDirection
from planner.plugins.science.astrometry.trajectories import trajectory_product
from planner.plugins.twin.spacecraft.ephemerides import trajectory_from_execution
from planner import MissionPlanner, World
from planner.domain import MissionProject
from planner.plugins.experiment.spacecraft.system_program import attach_observing_instrument
from planner.presets.spacecraft import build_spacecraft_input


# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
def make_observing_system():
    """Подготовить один носитель, приёмник и новое наблюдение без запуска SOAP."""
    source = build_spacecraft_input(exposure_s=3.0, scan_count=1)
    source.goals = Goals(name="no-observation-program")
    target = source.snapshot.config["sources"][0]
    target.update(mode="point", priority=1.0, scientific_value=1.0, urgency=0.0)
    contract = {
        "roll_rad": 0.0,
        "pointing_tolerance_rad": 0.0001,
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
    world = World("observing-program", title="spacecraft-observatory", model=source)
    body = world.spacecraft(name="body", title="Учебный аппарат")
    receiver = world.mount("receiver", on=body, title="Приёмник")
    star = world.source(target["source_id"], name="target", title="Учебный источник")
    world.observe(star, with_instrument=receiver, exposure=2., name="record-signal")
    system = world.build()
    project.add_item(system)
    return (MissionPlanner(project), system)


def make_ground_request(execution):
    """Создать явные учебные условия станции и фиксированное задание сопровождения."""
    original = execution.schedule.snapshot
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
        "receiver": {
            "beam_deg": 1.0,
            "pointing_error_deg": 0.02,
            "pointing_source": "Учебный предел ошибки сопровождения на всём интервале",
        },
        "visibility_numerics": {"angular_speed_bound_rad_s": 0.01},
        "provenance": {"kind": "synthetic; location constructed for this short example"},
    }
    direction = TrajectoryDirection(trajectory, station, original.epoch_utc, eop)
    station["initial_state"] = dict(zip(("az_deg", "el_deg"), direction(0.0), strict=True))
    scene = ModelSnapshot(
        name="ground-conditions",
        domain="antennaarray",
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
    )
    goals = Goals(name="contacts")
    goals.add(goal)
    plan = ScheduleCandidate(
        name="ground-plan",
        snapshot=scene,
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
    return (plan, trajectory_product("spacecraft-trajectory", trajectory))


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
