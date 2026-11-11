"""Запись на борту и допуск передачи наземной станцией; --run включает SOAP.

Учебный фиксированный план, не оптимизация общего transfers и не RF-приёмка.
Сначала геометрия задаёт учебную станцию, затем рассчитывается окончательный
план борта, его сопровождение и повтор борта с разрешением на поток.
"""

import argparse
from copy import deepcopy
from pathlib import Path
from runpy import run_path

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import Action, MissionProject, ObservationGoal, ScheduleCandidate, TimeWindow
from mission_planner.scenarios.astrometry.trajectories import trajectory_product
from mission_planner.scenarios.data_transport.reception import receiver_admission
from mission_planner.scenarios.spacecraft.ephemerides import trajectory_from_execution
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent


def run_example():
    """Выполнить короткий опыт: 750 byte записи, 200 byte передачи по допуску."""
    source = demo_intent(exposure_s=3.0, scan_count=1)
    goal = source.goals.get_items()[0]
    groups = len(source.scenario.config["resources"]["storage"]["capacity_bytes"])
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
    source.scenario.config["resources"]["storage"]["fifo_tracking"] = True
    planner = MissionPlanner(MissionProject(name="receiver-permission"))
    plan = ScheduleCandidate(
        name="body-plan",
        scenario=source.scenario.clone(),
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
        raise RuntimeError([v.to_dict() for v in preliminary.feedback.violations])
    helper = Path(__file__).resolve().parents[1] / "antenna/41_spacecraft_tracking.py"
    ground_plan, _ = run_path(str(helper))["make_ground_request"](preliminary)
    station = ground_plan.scenario.config["stations"][0]
    mount = {
        "mount_to_body_matrix": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
        "az_limits_deg": [-360.0, 360.0],
        "el_limits_deg": [-90.0, 90.0],
        "ground_min_elevation_deg": 10.0,
        "beam_deg": 2.0,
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
        windows=[TimeWindow(name="command", start_s=2.0, end_s=7.0)],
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
    # Теперь состав и расписание фиксированы: именно их версия попадёт в допуск.
    checked = planner.check(plan)
    body = planner.simulate(checked)
    if not body.success:
        raise RuntimeError([v.to_dict() for v in body.feedback.violations])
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
        capacity_bps=800.0,
        capacity_source="Учебная ёмкость; RF-бюджет не рассчитан",
    )
    planner.project.add_item(permission)
    # Та же операция работает через HTTP/worker: inputs содержит имена объектов проекта.
    final = planner.simulate(planner.check(checked, inputs={station["station_id"]: permission.name}))
    if not final.success:
        raise RuntimeError([v.to_dict() for v in final.feedback.violations])
    state = final.final_state["resources"]
    sent = sum(sum(row["sent_bytes"]) for row in final.telemetry if "sent_bytes" in row)
    stored = sum(state["storage_used_bytes"])
    assert sent == 200.0 and stored == 550.0, (sent, stored)
    assert state["data_delivery_clock"]["status"] == "UNKNOWN"
    return planner, {
        "preliminary": body,
        "ground": ground,
        "permission": permission,
        "final": final,
        "sent_bytes": sent,
        "stored_bytes": stored,
    }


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
