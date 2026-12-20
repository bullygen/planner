"""Запись на борту и допуск передачи наземной станцией; --run включает SOAP.

Учебный фиксированный план, не оптимизация общего transfers и не RF-приёмка.
Сначала геометрия задаёт учебную станцию, затем рассчитывается окончательный
план борта, его сопровождение и повтор борта с разрешением на поток.
"""

import argparse
from copy import deepcopy
from planner.errors import error_code
from planner import MissionPlanner
from planner.domain import Action, MissionProject, ObservationGoal, ScheduleCandidate
from planner.plugins.science.astrometry.trajectories import trajectory_product
from planner.plugins.experiment.data_transport.reception import receiver_admission
from planner.plugins.twin.spacecraft.ephemerides import trajectory_from_execution
import math
import erfa
from planner.domain import EngineProfile, Goals, ModelSnapshot
from planner.physics.astrometry.geometry import earth_matrix, eop_values
from planner.physics.astrometry.moving_target import TrajectoryDirection
from planner.presets.spacecraft import build_spacecraft_input


# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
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
            "capacity_bps": 800.0,
            "capacity_source": "Учебная ёмкость без расчёта радиобюджета",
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


def run_example():
    """Выполнить короткий опыт: 750 byte записи, 200 byte передачи по допуску."""
    source = build_spacecraft_input(exposure_s=3.0, scan_count=1)
    goal = source.goals.get_items()[0]
    groups = len(source.snapshot.config["resources"]["storage"]["capacity_bytes"])
    route = [1.0] + [0.0] * (groups - 1)
    goal.parameters["bands"] = ["GP2"]
    goal.parameters["recording_streams"] = [
        {
            "band": "GP2",
            "sample_rate_hz": 1000.0,
            "bits_per_sample": 2,
            "streams": 1,
            "representation": "real",
            "group_fractions": route,
        }
    ]
    source.snapshot.config["resources"]["storage"]["fifo_tracking"] = True
    planner = MissionPlanner(MissionProject(name="receiver-permission"))
    plan = ScheduleCandidate(
        name="body-plan",
        snapshot=source.snapshot.clone(),
        goals=source.goals.clone(),
        actions=[
            Action(
                name=goal.name,
                goal_id=goal.name,
                kind=goal.kind,
                target_id=goal.target_id,
                resources=goal.resources,
                start_s=2.0,
                duration_s=3.0,
                parameters=deepcopy(goal.parameters),
            )
        ],
    )
    preliminary = planner.simulate(planner.check(plan))
    if not preliminary.success:
        violations = [v.to_dict() for v in preliminary.feedback.violations]
        raise RuntimeError(f"{error_code('EXAMPLE_EXECUTION_FAILED')}: {violations}")
    ground_plan, _ = make_ground_request(preliminary)
    station = ground_plan.snapshot.config["stations"][0]
    mount = {
        "mount_to_body_matrix": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
        "az_limits_deg": [-360.0, 360.0],
        "el_limits_deg": [-90.0, 90.0],
        "ground_min_elevation_deg": 10.0,
        "beam_deg": 2.0,
        "axis_drive": {
            "initial_deg": [-114.75, -0.92],
            "max_speed_deg_s": [0.18, 0.12],
            "acceleration_deg_s2": [0.08, 0.06],
            "prepoint_s": 2.0,
            "source": "Учебный привод. Начальное направление на станцию в осях крепления",
        },
        "attitude_knowledge_deg": 0.01,
        "rate_knowledge_deg_s": 0.001,
        "max_direction_rate_deg_s": 0.25,
    }
    params = {
        "soap": {"kind": "none"},
        "produces_observations": False,
        "compatibility_class": "downlink",
        "channel_ids": ["a"],
        "channel_rates_bps": [800.0],
        "data_mode": "independent",
        "additional_power_w": 2.0,
        "group_fractions": route,
        "ground_links": [
            {
                "channel_id": "a",
                "station_id": station["station_id"],
                "station_ecef_m": station["ecef_m"],
                "mount": mount,
            }
        ],
    }
    send = ObservationGoal(
        name="send",
        kind="downlink_a",
        target_id=station["station_id"],
        duration_s=5.0,
        resources=["brtk_a"],
        parameters=params,
    )
    plan.goals.add(send)
    plan.actions.append(
        Action(
            name=send.name,
            goal_id=send.name,
            kind=send.kind,
            target_id=send.target_id,
            start_s=2.0,
            duration_s=5.0,
            resources=send.resources,
            parameters=deepcopy(params),
        )
    )
    checked = planner.check(plan)
    body = planner.simulate(checked)
    if not body.success:
        violations = [v.to_dict() for v in body.feedback.violations]
        raise RuntimeError(f"{error_code('EXAMPLE_EXECUTION_FAILED')}: {violations}")
    orbit = trajectory_from_execution(body, max_gap_s=1.0)
    track = trajectory_product("sender-trajectory", orbit)
    planner.project.add_item(track)
    ground = planner.simulate(planner.check(ground_plan, inputs={"spacecraft-track": track.name}))
    permission = receiver_admission(
        "ground-permission",
        ground,
        track,
        target_id="spacecraft-track",
        station_id=station["station_id"],
        capacity_bps=station["receiver"]["capacity_bps"],
        capacity_source=station["receiver"]["capacity_source"],
    )
    planner.project.add_item(permission)
    final = planner.simulate(planner.check(checked, inputs={station["station_id"]: permission.name}))
    if not final.success:
        violations = [v.to_dict() for v in final.feedback.violations]
        raise RuntimeError(f"{error_code('EXAMPLE_EXECUTION_FAILED')}: {violations}")
    state = final.final_state["resources"]
    sent = sum((sum(row["sent_bytes"]) for row in final.telemetry if "sent_bytes" in row))
    stored = sum(state["storage_used_bytes"])
    assert sent == 200.0 and stored == 550.0, (sent, stored)
    assert state["data_delivery_clock"]["status"] == "UNKNOWN"
    return (
        planner,
        {
            "preliminary": body,
            "ground": ground,
            "permission": permission,
            "final": final,
            "sent_bytes": sent,
            "stored_bytes": stored,
        },
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run", action="store_true", help="Выполнить три коротких запуска SOAP и сопровождение"
    )
    if not parser.parse_args().run:
        print(
            "run_example() связывает бортовую запись, наземное сопровождение и допуск потока; --run выполняет опыт"
        )
        return
    _, result = run_example()
    print("Передано по модели, byte:", result["sent_bytes"])
    print("Осталось на борту, byte:", result["stored_bytes"])
    print("Время прихода и физический приём пакетов не определены")


if __name__ == "__main__":
    main()
