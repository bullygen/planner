"""Общее расписание: бортовое наблюдение, передача и научный скан приёмной сети.

--run включает один GDS и настоящие модели SOAP/антенн. Параметры учебные;
постоянный срок транспорта задан явно, RF-бюджет и научный L4 выключены.
"""

import argparse
import json
from pathlib import Path

from planner import MissionPlanner
from planner.client.study import world_input
from planner.program_source import experiment
from planner.world_source import load_world_project
from planner.errors import error_code, PlannerError
from planner.presets.tracking import delivery_order, make_experiment, make_pair_experiment, recording_cycles, set_session_horizon


def make_project(**options):
    if options:
        return make_variant(**options)
    return load_world_project(__file__, 'world.py')


def make_variant(*, rounds=1, first_delivery_deadline_s=None, acquisition_s=None):
    """Повторять запись и приём с теми же аппаратами из world.py."""
    if type(rounds) is not int or rounds < 1:
        raise PlannerError('EXAMPLE_ROUNDS_INVALID', 'Нужно положительное число циклов')
    if acquisition_s is not None:
        if acquisition_s < 0:
            raise PlannerError('EXAMPLE_DELIVERY_TIME', 'Время наведения не может быть отрицательным')
        if acquisition_s == 0:
            planner, _ = make_pair_experiment(rounds=rounds, acquisition_s=0.)
            with planner:
                return planner.project
        first_delivery_deadline_s = 15. + acquisition_s
    project = make_project()
    world = world_input(project).data
    first = world['transfers'][0]['deadline_s'] if first_delivery_deadline_s is None else first_delivery_deadline_s
    if first <= 0:
        raise PlannerError('EXAMPLE_DELIVERY_TIME', 'Срок поступления первой записи должен быть положительным')
    set_session_horizon(project, world, first + 20. * (rounds-1) + 5.)
    recording_cycles(world, rounds=rounds, first_deadline_s=first)
    return project


@experiment('shared-receiver-program')
def run_experiment(planner, project):
    """Общий GDS размещает контакты. Два SOAP и привод станции исполняют один план."""
    world = project.get_item("two-spacecraft")
    program = planner.prepare(world)
    schedule = planner.schedule(program)
    check = planner.check(schedule)
    execute = planner.simulate(check, seed=42)
    delivery = planner.inspect(execute, get="final_state")
    return check, execute, delivery["transfers"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run", action="store_true", help="Выполнить общий поиск и связанные физические расчёты"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--two-spacecraft", action="store_true", help="Использовать программу мира с двумя КА (по умолчанию)")
    mode.add_argument("--single-spacecraft", action="store_true", help="Отдельный учебный пример для одного КА")
    parser.add_argument("--rounds", type=int, default=1, help="Число циклов наблюдения и приёма пары КА")
    parser.add_argument("--stages", type=Path, help="Сохранить результаты этапов программы двух КА")
    args = parser.parse_args()
    if not args.single_spacecraft:
        project = make_project() if args.rounds == 1 else make_project(rounds=args.rounds)
        with MissionPlanner(project) as planner:
            if not args.run:
                program = planner.prepare(world_input(project))
                print("Цели общей программы:", [goal.name for goal in program.goals.get_items()])
                return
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
    planner, system = make_experiment()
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
