"""Прибор на аппарате и общая программа; --run включает короткий настоящий SOAP.

Все параметры учебные. Синтетическая научная генерация выключена; считается
ориентация и запись цифрового потока. Без --run создаются только входы.
Общее observations переводится в обычные ObservationGoal.
Подготовленные цели показываются до запуска физических моделей.
"""

import argparse
from planner.errors import error_code
from planner import MissionPlanner, World
from planner.domain import Goals, MissionProject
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
def make_experiment():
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
        print(type(goal).__name__, goal.name, goal.kind, goal.target_id, goal.duration_s, goal.resources)
    if not args.run:
        print("Подготовлена задача:", program.name, "из состава", system.name)
        return
    result = planner.evaluate(program, repair_limit=0)
    if not result.feasible:
        violations = [v.to_dict() for v in result.schedule.violations]
        raise RuntimeError(f"{error_code('EXAMPLE_INFEASIBLE')}: {violations}")
    if result.twin is None or not result.twin.success:
        violations = [v.to_dict() for v in result.twin.feedback.violations] if result.twin else []
        raise RuntimeError(f"{error_code('EXAMPLE_EXECUTION_FAILED')}: Нет подтверждения L3. {violations}")
    print("Подтверждённые действия:", [(a.goal_id, a.duration_s) for a in result.twin.executed_actions])
    print("Содержимое накопителей, byte:", result.twin.final_state["resources"]["storage_used_bytes"])
    print("Научная генерация включена:", result.science is not None)


if __name__ == "__main__":
    main()
