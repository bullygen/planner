"""Прибор на аппарате и общая программа; --run включает короткий настоящий SOAP.

Все параметры учебные. Синтетическая научная генерация выключена; считается
ориентация и запись цифрового потока. Без --run создаются только входы.
Общее observations переводится в обычные ObservationGoal, которые пример 37
создаёт вручную. Подготовленные цели показываются до запуска физических моделей.
"""

import argparse

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import Goals, MissionProject
from mission_planner.scenarios.composition import compose_experiment
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.spacecraft.system_program import attach_observing_instrument


def make_experiment():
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run", action="store_true", help="Выполнить общую программу через настоящий SoapAdapter"
    )
    args = parser.parse_args()
    planner, system = make_experiment()
    bound = planner.run_task(system, task="bind_experiment_system")
    program = planner.run_task(bound, task="compile_experiment_system")
    for goal in program.goals.get_items():
        print(type(goal).__name__, goal.name, goal.kind, goal.target_id,
              goal.duration_s, goal.resources)
    if not args.run:
        print("Подготовлена задача:", program.name, "из состава", system.name)
        return
    result = planner.evaluate(program, repair_limit=0)
    if not result.feasible or result.twin is None or not result.twin.success:
        raise RuntimeError([v.to_dict() for v in result.schedule.violations])
    print("Подтверждённые действия:", [(a.goal_id, a.duration_s) for a in result.twin.executed_actions])
    print("Содержимое накопителей, byte:", result.twin.final_state["resources"]["storage_used_bytes"])
    print("Научная генерация включена:", result.science is not None)


if __name__ == "__main__":
    main()
