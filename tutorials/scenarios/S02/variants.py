"""Построение других вариантов опыта по явным параметрам. Основной мир задан в world.py."""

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
from planner.presets.spacecraft import build_spacecraft_input
from astropy import units as u
from planner import World
from planner.presets.radiometer import Radiometer, add_wheel_unloads, set_reference_pointing, start_at_reference


def receiver_setup():
    """Параметры установленного приёмника. SEFD задаёт уровень теплового шума в Ян."""
    # aps:parameter receiver-title
    title = "Спектральный радиометр GP3"
    # aps:parameter receiver-sefd
    sefd_jy = 1000.0
    return title, sefd_jy


def model_names():
    """Новые входы сохраняются под отдельными именами при изменении прибора и программы."""
    # aps:parameter spacecraft-version
    physical = "spacecraft-demo"
    # aps:parameter world-version
    world = "radiometer-world"
    return physical, world


def make_configuration(target_id, *, band="GP3", reference_target=None, spectrum=False):
    """Синтетическая чувствительность, постоянный поток и отклик каналов."""
    # Полоса 1 MHz разбита на 32 канала. У крайних каналов нет обоих соседей.
    title, sefd_jy = receiver_setup()
    receiver = Radiometer(title, sefd=sefd_jy * u.Jy, band=band)
    return receiver.measurement(target_id, reference_target=reference_target, spectrum=spectrum)


def make_intent(*, seed=42, on_off=True, spectrum=True, wheel_dumps=True):
    """Задать экспозиции по 4 s и запись 0,5 MB/s. Вариант ON/OFF содержит два ON и общий OFF.

    seed сохраняется в задаче. Динамика исполняется внешней SOAP только при
    последующем вызове планирования или моделирования, а не этой фабрикой.
    """
    intent = build_spacecraft_input(seed=seed, exposure_s=4.0, scan_count=3 if on_off else 1)
    scene = intent.scenario
    goals = list(intent.goals.get_items())
    title, sefd_jy = receiver_setup()
    receiver = Radiometer(title, sefd=sefd_jy * u.Jy)
    if on_off:
        on_a, on_b, off = goals
        # Оба источника имеют заданные синтетические потоки. Разные направления
        # требуют проверки фактического манёвра SOAP между экспозициями.
        reference = set_reference_pointing(scene, off)
    else:
        reference = None
    instrument = receiver.measurement(goals[0].target_id, reference_target=reference, spectrum=spectrum)
    if on_off:
        receiver.spectrum(instrument, on=[on_a, on_b], reference=off)
    # Источник определяет направление. Смонтированный прибор задаёт единую
    # схему записи и допуск наведения для всех экспозиций программы мира.
    intent = receiver.mount(intent, measurement=instrument, position_m=[0., 0., 0.], quaternion_wxyz=[1., 0., 0., 0.])
    if on_off:
        # Начальное состояние и связь с общим OFF задаются до расчёта.
        # Поворот от OFF к ON рассчитывает SOAP из фактического состояния.
        start_at_reference(intent, off, before=[] if wheel_dumps else [on_a, on_b])
    if wheel_dumps:
        # После первой разгрузки давление света и гравитационный момент
        # продолжают менять момент маховиков между наблюдениями.
        # Начальное состояние из soap_configuration — покой. Измеряем накопление
        # при разгоне, торможении и удержании под внешними моментами в самом опыте.
        # Снять общий OFF первым, затем один раз навестись на источник.
        # Две научные экспозиции разделены разгрузкой и восстановлением наведения.
        # Очерёдность нужна для измерения влияния разгрузки между двумя ON.
        # Смежность уже задана dump_and_stabilize.
        add_wheel_unloads(intent)
    intent.name = model_names()[0]
    return intent


def observing_program(intent):
    """Составить наблюдения ON и OFF на одном телескопе по указанным экспозициям."""
    world = World(model_names()[1], title="Одиночный телескоп", model=intent)
    telescope = world.spacecraft()
    receiver = world.mount("radiometer", on=telescope)
    sources = {s["source_id"]: world.source(s["source_id"]) for s in intent.scenario.config["sources"]}
    for goal in intent.goals.get_items():
        if goal.kind == "point":
            world.observe(sources[goal.target_id], with_instrument=receiver,
                          exposure=goal.duration_s, name=goal.name)
    return world


def make_observations(intent):
    """Для каждого ON и OFF заданы источник и длительность экспозиции. Разгрузки остаются в программе носителя."""
    return observing_program(intent).observations


def observation_edits():
    """Правки строк привязаны к ID скана и содержимому исходной версии."""
    # aps:parameter scan-edits
    edits = []
    return edits


def make_world(intent):
    """Носитель, радиометр и два направления той же наблюдательной программы."""
    return observing_program(intent).build(observation_edits=observation_edits())


def make_variant(*, intent=None, **options):
    from planner.domain import MissionProject
    if intent is None:
        intent = make_intent(**options)
    project = MissionProject(name="experiment")
    project.add_item(intent)
    project.add_item(make_world(intent))
    return project


def prepared_bindings(project):
    physical, world = model_names()
    scans = make_observations(project.get_item(physical))
    return {"physical": physical, "world": world}, {"scan-edits": scans}
