"""S02. Спектральная линия, общий опорный скан и две разгрузки космического телескопа.

Открытая программа соединяет GDS, SOAP и радиометр. Пример использует
учебные коэффициенты и испытательную конфигурацию системы разгрузки.
"""

import argparse
import json
from pathlib import Path

from planner.client.study import observation_results, world_input
from planner.program_source import experiment
from planner.world_source import load_world_project, run_world_program

from planner.presets.radiometer import short_program, without_unloads


def make_project(**options):
    if options:
        return make_variant(**options)
    return load_world_project(__file__, 'world.py')


def make_variant(*, wheel_dumps=True, seed=None, on_off=True, spectrum=True):
    """Укоротить текущую программу, оставив в силе калибровку из world.py."""
    project = make_project()
    intent = world_input(project, 'spacecraft')
    if seed is not None:
        intent.seed = intent.scenario.seed = seed
    world = world_input(project).data
    if not wheel_dumps or not on_off:
        without_unloads(intent, world)
    if not on_off:
        short_program(intent, world)
        world["horizon_s"] = intent.scenario.horizon_s
        intent.scenario.config['constraints'] = []
    elif not spectrum:
        intent.scenario.config['science']['radiometer'].pop('line_spectrum', None)
    return project


def make_intent(**options):
    return world_input(make_project(**options), 'spacecraft')


@experiment('spectral-line')
def run_experiment(planner, project):
    """Связать отсчёт потока с выполненной экспозицией и оценкой его ошибки."""
    world = project.get_item("radiometer-world")
    program = planner.prepare(world)
    schedule = planner.schedule(program)
    check = planner.check(schedule)
    execute = planner.simulate(check, seed=42)
    measure = planner.synthesize(execute, seed=42)
    estimate = planner.infer(measure)
    return check, execute, measure, estimate


def main():
    """Сохранить постановку и, по выбору, результаты её пяти операций."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stages", action="store_true", help="Выполнить L2–L4 и записать результаты рядом с входом")
    parser.add_argument("--short", action="store_true", help="Только научные экспозиции и наведение на OFF")
    args = parser.parse_args()
    project = make_project(wheel_dumps=False) if args.short else make_project()
    intent = world_input(project, 'spacecraft')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(intent.to_dict(), ensure_ascii=False, indent=2) + "\n")
    if args.stages:
        result = observation_results(project, run_experiment)
        args.output.with_suffix('.stages.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(args.output)


if __name__ == "__main__":
    run_world_program(main, make_project, run_experiment, generator='radiometer')
