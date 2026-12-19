"""Независимые фабрики для своих опытов. Стандартную программу задаёт world.py."""

from astropy import units as u
from planner import World
from planner.presets.radiometer import Radiometer, add_wheel_unloads, set_reference_pointing, start_at_reference
from planner.presets.spacecraft import build_spacecraft_input


def make_configuration(target_id, *, band="GP3", reference_target=None, spectrum=False):
    """Синтетическая чувствительность, постоянный поток и отклик каналов."""
    # Полоса 1 MHz разбита на 32 канала. У крайних каналов нет обоих соседей.
    title, sefd_jy = "Спектральный радиометр GP3", 1000.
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
    receiver = Radiometer("Спектральный радиометр GP3", sefd=1000 * u.Jy)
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
        # Следующие условия относятся к программе ON/OFF при включённых разгрузках.
        # После первой разгрузки давление света и гравитационный момент
        # продолжают менять момент маховиков между наблюдениями.
        # Начальное состояние из soap_configuration — покой. Измеряем накопление
        # при разгоне, торможении и удержании под внешними моментами в самом опыте.
        # Снять общий OFF первым, затем один раз навестись на источник.
        # Две научные экспозиции разделены разгрузкой и восстановлением наведения.
        # Очерёдность нужна для измерения влияния разгрузки между двумя ON.
        # Смежность уже задана dump_and_stabilize.
        add_wheel_unloads(intent)
    return intent


def make_world(intent, name):
    """Носитель, радиометр и два направления той же наблюдательной программы."""
    world = World(name, title="Телескоп с двухсекционным экраном", model=intent)
    telescope = world.spacecraft()
    receiver = world.mount("radiometer", on=telescope)
    sources = {s["source_id"]: world.source(s["source_id"]) for s in intent.scenario.config["sources"]}
    for goal in intent.goals.get_items():
        if goal.kind == "point":
            world.observe(sources[goal.target_id], with_instrument=receiver, exposure=goal.duration_s, name=goal.name)
    return world.build()


def trial_names():
    telescope = "telescope-trial"
    world = "screen-trial"
    return telescope, world


def prepared_bindings(project):
    telescope, world = trial_names()
    return {"world": world, "reference": "screen-reference", "telescope": telescope,
            "reference_telescope": "telescope-reference"}, None
