"""Общее расписание: бортовое наблюдение, передача и научный скан приёмной сети.

--run включает один GDS и настоящие модели SOAP/антенн. Параметры учебные;
постоянный срок транспорта задан явно, RF-бюджет и научный L4 выключены.
"""

from planner.errors import PlannerError, error_code
from planner.presets.tracking import (
    delivery_order, make_experiment, make_observing_system, prepare_pointing,
    recording_cycles, shared_station_array,
)

# Учебный радиотелескоп: орбитальное состояние, маховики, геометрия SOAP и ресурсы.
# Начало задано по UTC. Интервал расчёта, шаг интегрирования и период
# записи телеметрии указаны в секундах. Сетку планирования задаёт L2.
# Геоцентрическое инерциальное состояние: x,y,z в km; vx,vy,vz в km/s.
# Начальная ориентация корпуса: кватернион [w,x,y,z], единичная норма.
# Программа наблюдений ниже может явно заменить его наведением на цель.
# angular_velocity. rad/s в осях корпуса.
# inertia_tensor. Главные моменты, kg*m^2.
# mass. Масса аппарата в сборе, кг.
# Плоские поверхности в осях корпуса: центры в m относительно центра
# масс, единичные нормали, площади в m^2. Оптические коэффициенты
# reflectivity/specularity безразмерны и не являются КПД батареи.
# Две панели: rai задаёт ось поворота SOAP (0=X, 1=Y, 2=Z; -1=неподвижна).
# Это геометрия для сил/моментов излучения. Электрический баланс
# определяется отдельными, явно заданными параметрами resources.
# Одна запись parameters описывает пирамиду из четырёх маховиков.
# Углы установки — deg; инерция ротора — kg*m^2; масса — kg.
# initial_speed. Четыре скорости, rad/s.
# speed_limit. rad/s; предел момента H=Izz*speed_limit.
# dump_speed. dH/dt при разгрузке и разгоне: N*m, несмотря на название *_speed.
# Ноль не означает выключение привода; задавайте параметры явно.
# control_order. Маховики; второй орган выключен.
# Команды stop/scan/slew/dump задаются программой опыта отдельно.
# Штатные имена таблиц установленного SOAP: поле Земли, ориентация Земли,
# секунды координации, эфемериды, гравитационные константы и магнитное поле.
# Имена радиоканалов и их RF/IF границы заданы в этом опыте явно.
# RF в GHz; максимальная мгновенная полоса в Hz, не частота отсчётов.
# Параметры питания, накопителей, тепловой модели и топлива:
# battery: заряд/ёмкость/резерв в Ah, напряжение в V, КПД безразмерны;
# storage: ёмкости в byte, mapping связывает полосы приёмников с накопителями;
# formatter/base_power_w: мощности в W; числа здесь — явные допущения примера;
# solar_array: эффективная электрическая площадь 8.17 m^2 задана отдельно
# от геометрических панелей SOAP; для своего аппарата согласуйте эти входы.
# thermal: температуры K, теплоёмкость J/K, площадь радиатора m^2, потоки W;
# initial_propellant_kg/propellant_reserve_kg: начальная масса и резерв топлива.
# cryogenic_receiver_groups. Явная зависимость этих каналов от охлаждения.
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs, soap_configuration

import argparse
from planner.program_source import project_program
from planner.client.project_inputs import apply_input_versions, run_program
import json
from pathlib import Path
import math
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.plugins.experiment.experiment_system import system_product



INPUT_VERSIONS = {}


def make_pair_experiment(*, rounds=1, first_delivery_deadline_s=77., acquisition_s=None):
    """Два разных состояния аппаратов, совместная запись и последовательный приём."""
    # Каждый новый контакт доставляет запись именно своего цикла.
    # Перед первым сеансом привод наземной антенны выходит из заданного стояночного положения.
    if type(rounds) is not int or rounds < 1:
        raise PlannerError("EXAMPLE_ROUNDS_INVALID", "Нужно положительное число циклов записи и передачи")
    # Сохранённые вызовы передавали добавочное время до первого срока доставки.
    if acquisition_s is not None:
        if acquisition_s < 0:
            raise PlannerError("EXAMPLE_DELIVERY_TIME", "Добавочное время сеанса должно быть неотрицательным")
        first_delivery_deadline_s = 15. + acquisition_s
    if not math.isfinite(first_delivery_deadline_s) or first_delivery_deadline_s <= 0.:
        raise PlannerError("EXAMPLE_DELIVERY_TIME", "Срок поступления первой записи должен быть положительным")
    cycle_s = 20.
    horizon = first_delivery_deadline_s + (rounds-1)*cycle_s + 5.
    # Состояния двух спутников разнесены на 1 км вдоль оси X геоцентрической системы.
    models, definition = shared_station_array(horizon_s=horizon, separation_km=1., initial_slew=acquisition_s != 0.)
    # У обоих бортов одна возможность связи после записи и один срок доставки.
    # Только GDS назначает порядок и моменты контактов с общей станцией.
    recording_cycles(definition, rounds=rounds, first_deadline_s=first_delivery_deadline_s, cycle_s=cycle_s)
    pair = system_product("two-spacecraft", definition)
    project = MissionProject(name="shared-receiver")
    for item in (*models, pair):
        project.add_item(item)
    return (MissionPlanner(project), pair)


def make_project(*, rounds=1, first_delivery_deadline_s=77., acquisition_s=None):
    """Три нативных входа и общий мир с заявками на связь обоих аппаратов."""
    planner, _ = make_pair_experiment(rounds=rounds, first_delivery_deadline_s=first_delivery_deadline_s, acquisition_s=acquisition_s)
    with planner:
        return apply_input_versions(planner.project, INPUT_VERSIONS)


PROJECT_CODE = project_program(
    'shared-receiver-program',
    inputs='two-spacecraft',
    region='delivery',
)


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


# Подготовка отдельным заданием. В снимок входят переносимые ссылки на научные файлы проекта.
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
        project = make_project(rounds=args.rounds)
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
    # В конструкторе этот же вызов готовит переносимые научные входы проекта.
    run_program(main, make_project, PROJECT_CODE)
