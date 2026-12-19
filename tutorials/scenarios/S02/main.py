"""S02. Спектральная линия, общий опорный скан и две разгрузки космического телескопа.

Открытая программа соединяет GDS, SOAP и радиометр. Пример использует
учебные коэффициенты и испытательную конфигурацию системы разгрузки.
"""

import argparse
import json
from pathlib import Path
from runpy import run_path

from planner import MissionPlanner
from planner.world_source import load_world_project, run_world_program

variants = run_path(str(Path(__file__).with_name("variants.py")))
receiver_setup = variants["receiver_setup"]
model_names = variants["model_names"]
make_configuration = variants["make_configuration"]
make_intent = variants["make_intent"]
observing_program = variants["observing_program"]
make_observations = variants["make_observations"]
observation_edits = variants["observation_edits"]
make_world = variants["make_world"]
make_variant = variants["make_variant"]
prepared_bindings = variants["prepared_bindings"]


def make_project(**options):
    if options:
        return make_variant(**options)
    return load_world_project(__file__, 'world.py')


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
    project = make_project(wheel_dumps=False) if args.short else make_project()
    intent = project.get_item("spacecraft-demo")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(intent.to_dict(), ensure_ascii=False, indent=2) + "\n")
    if args.stages:
        with MissionPlanner(project) as planner:
            values = run_experiment(planner, project)
            result = {key: value.to_dict() for key, value in
                      zip(("plan", "execution", "measurements", "estimate"), values, strict=True)}
        args.output.with_suffix(".stages.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(args.output)


if __name__ == "__main__":
    run_world_program(main, make_project, __file__)
