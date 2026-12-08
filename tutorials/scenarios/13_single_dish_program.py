"""S02. Спектральная линия, общий опорный скан и две разгрузки космического телескопа.

Открытая программа соединяет GDS, SOAP и радиометр. Пример использует
учебные коэффициенты и испытательную конфигурацию системы разгрузки.
"""

# Учебный радиотелескоп: орбитальное состояние, маховики, геометрия SOAP и ресурсы.
from planner.presets.spacecraft import build_spacecraft_input, resource_inputs, soap_configuration
import argparse
from planner.program_source import instrument_title, object_name, observation_times, project_program, radiometer_sefd
from planner.client.project_inputs import apply_input_versions, run_program
import json
from pathlib import Path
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


# Новые версии мира и физических входов из конструктора; исходные модели строятся ниже по своим параметрам.
INPUT_VERSIONS = {}


def make_project(*, intent=None, **options):
    from planner.domain import MissionProject
    if intent is None:
        intent = make_intent(**options)
    project = MissionProject(name="experiment")
    project.add_item(intent)
    project.add_item(make_world(intent))
    return apply_input_versions(project, INPUT_VERSIONS)


PROJECT_CODE = project_program(
    'spectral-line',
    inputs='radiometer-world',
    region='radiometry',
    world=True,
    observations='radiometer-world',
    generator='radiometer',
    parameters={
        'spacecraft-version': object_name('model_names', 'physical', title='Название аппарата'),
        'world-version': object_name('model_names', 'world', title='Название программы'),
        'receiver-title': instrument_title('receiver_setup', 'radiometer'),
        'receiver-sefd': radiometer_sefd('receiver_setup'),
        'scan-edits': observation_times('observation_edits'),
    },
)


def run_experiment(planner, project):
    """Связать отсчёт потока с выполненной экспозицией и оценкой его ошибки."""
    world = project.get_item("radiometer-world")
    # aps:region radiometry v2
    # aps:node program
    intent = planner.prepare(world)
    # aps:node schedule
    schedule = planner.schedule(intent)
    # aps:node check
    checked = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node measure
    measurements = planner.synthesize(execution, seed=42)
    # aps:node estimate
    estimate = planner.infer(measurements)
    # aps:end radiometry
    return checked, execution, measurements, estimate


def main():
    """Сохранить постановку и, по выбору, результаты её пяти операций."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stages", action="store_true", help="Выполнить L2–L4 и записать результаты рядом с входом")
    parser.add_argument("--short", action="store_true", help="Только научные экспозиции и наведение на OFF")
    args = parser.parse_args()
    intent = make_intent(wheel_dumps=not args.short)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(intent.to_dict(), ensure_ascii=False, indent=2) + "\n")
    if args.stages:
        from planner import MissionPlanner
        project = make_project(intent=intent)
        with MissionPlanner(project) as planner:
            values = run_experiment(planner, project)
            result = {key: value.to_dict() for key, value in
                      zip(("plan", "execution", "measurements", "estimate"), values, strict=True)}
        args.output.with_suffix(".stages.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(args.output)


def prepared_bindings(project):
    physical, world = model_names()
    scans = make_observations(project.get_item(physical))
    return {"physical": physical, "world": world}, {"scan-edits": scans}


if __name__ == "__main__":
    # В конструкторе этот же вызов готовит переносимые научные входы проекта.
    run_program(main, make_project, PROJECT_CODE, prepared=prepared_bindings)
