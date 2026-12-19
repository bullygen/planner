"""Общее расписание: бортовое наблюдение, передача и научный скан приёмной сети.

--run включает один GDS и настоящие модели SOAP/антенн. Параметры учебные;
постоянный срок транспорта задан явно, RF-бюджет и научный L4 выключены.
"""

import argparse
import json
from pathlib import Path
from runpy import run_path

from planner import MissionPlanner
from planner.world_source import load_world_project
from planner.errors import error_code
from planner.presets.tracking import delivery_order, make_experiment

variants = run_path(str(Path(__file__).with_name("variants.py")))
make_pair_experiment = variants["make_pair_experiment"]
make_variant = variants["make_variant"]


def make_project(**options):
    if options:
        return make_variant(**options)
    return load_world_project(__file__, 'world.py')


def run_experiment(planner, project):
    """Общий GDS размещает контакты. Два SOAP и привод станции исполняют один план."""
    world = project.get_item("two-spacecraft")
    # aps:region delivery v2
    # aps:node program
    intent = planner.prepare(world)
    # aps:node schedule
    schedule = planner.schedule(intent)
    # aps:node check
    checked = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node delivery
    final_state = planner.inspect(execution, get="final_state")
    # aps:end delivery
    return checked, execution, final_state["transfers"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run", action="store_true", help="Выполнить общий поиск и связанные физические расчёты"
    )
    parser.add_argument(
        "--two-spacecraft", action="store_true", help="Два аппарата и один наземный получатель"
    )
    parser.add_argument("--rounds", type=int, default=1, help="Число циклов наблюдения и приёма пары КА")
    parser.add_argument("--stages", type=Path, help="Сохранить результаты этапов программы двух КА")
    args = parser.parse_args()
    if args.two_spacecraft and args.run:
        project = make_project() if args.rounds == 1 else make_project(rounds=args.rounds)
        with MissionPlanner(project) as planner:
            plan, execution, transfers = run_experiment(planner, project)
            if plan.status != "FEASIBLE":
                violations = [v.to_dict() for v in plan.violations] or execution.feedback
                raise RuntimeError(f"{error_code('EXAMPLE_INFEASIBLE')}: {violations}")
            if not execution.success:
                raise RuntimeError(f"{error_code('EXAMPLE_EXECUTION_FAILED')}: {execution.feedback}")
            print("Доставка:", transfers)
            if args.stages:
                from planner.runtime.system_science import iter_system_executions
                models = {name: result.telemetry for name, result, _ in iter_system_executions(planner, execution)}
                args.stages.write_text(json.dumps({"plan": plan.to_dict(), "execution": execution.to_dict(),
                                                   "transfers": transfers, "model_telemetry": models}, ensure_ascii=False))
        return
    planner, system = make_pair_experiment(rounds=args.rounds) if args.two_spacecraft else make_experiment()
    program = planner.prepare(system)
    print(
        "Цели общей программы:",
        [(goal.name, goal.kind, goal.resources) for goal in program.goals.get_items()],
    )
    if args.run:
        result = planner.evaluate(program, repair_limit=0)
        if not result.feasible:
            violations = [v.to_dict() for v in result.schedule.violations]
            raise RuntimeError(f"{error_code('EXAMPLE_INFEASIBLE')}: {violations}")
        print(
            "Расписание:",
            [(action.goal_id, action.start_s, action.duration_s) for action in result.schedule.actions],
        )
        print("Доставка:", result.twin.final_state["transfers"])
        print("Научная генерация:", result.science is not None)


if __name__ == "__main__":
    main()
