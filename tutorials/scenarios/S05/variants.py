"""Построение других вариантов опыта по явным параметрам. Основной мир задан в world.py."""

from planner.errors import PlannerError
from planner.presets.tracking import recording_cycles, shared_station_array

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

import math
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.plugins.experiment.experiment_system import system_product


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


def make_variant(*, rounds=1, first_delivery_deadline_s=77., acquisition_s=None):
    """Три нативных входа и общий мир с заявками на связь обоих аппаратов."""
    planner, _ = make_pair_experiment(rounds=rounds, first_delivery_deadline_s=first_delivery_deadline_s, acquisition_s=acquisition_s)
    with planner:
        return planner.project
