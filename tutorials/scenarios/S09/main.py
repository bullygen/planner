"""S09. Запись двух бортов, доставка на общую станцию, ARIADNA и совместная оценка потока.

Первый скан измеряет опорный источник. Затем оба КА поворачиваются и записывают
исследуемую цель. Все аппаратные параметры ниже являются явными учебными входами.
"""

import argparse
import json
from pathlib import Path
from runpy import run_path

from planner import MissionPlanner
from planner.world_source import load_world_project

variants = run_path(str(Path(__file__).with_name("variants.py")))
earth_orientation = variants["earth_orientation"]
add_ground_observer = variants["add_ground_observer"]
make_variant = variants["make_variant"]
bandwidth_design = variants["bandwidth_design"]


def make_project(*args, **options):
    if args or options:
        return make_variant(*args, **options)
    return load_world_project(__file__, 'world.py')


def run_experiment(planner, project):
    """Назначить общие времена, исполнить оба борта, совместно коррелировать и оценить поток."""
    world = project.get_item("space-space-array")
    # aps:region correlate v2
    # aps:node program
    intent = planner.prepare(world)
    # aps:node schedule
    schedule = planner.schedule(intent)
    # aps:node check
    checked = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node measure
    visibilities = planner.synthesize(execution, seed=42)
    # aps:node estimate
    flux = planner.infer(visibilities)
    # aps:end correlate
    return checked, execution, visibilities, flux


def search_bandwidth(planner,project):
    """Сохранить результаты штатного L1, используя переменные и критерии данного мира."""
    world_name = 'space-space-array'
    return planner.run_task(project.get_item(world_name), task="optimize_experiment_system")


def local_project(ephemeris, eop):
    """Подставить местные таблицы ARIADNA в редактируемый мир."""
    if eop is None:
        import ariadna_data
        eop = ariadna_data.catalogue_directory() / "EOPC04_14_IAU2000_62-now.cat"
    project = make_project()
    item = project.get_item("space-space-array")
    delay = item.data["joint_science"]["config"]["delay_model"]
    orientation = earth_orientation(item.data["epoch_utc"], eop, None)
    for model in project.get_all().values():
        if hasattr(model, "scenario"):
            model.scenario.config["eop"] = orientation.copy()
    del delay["file_refs"]
    delay["ephemeris_path"] = str(ephemeris.expanduser().resolve(strict=True))
    delay["eop_path"] = str(eop.expanduser().resolve(strict=True))
    return project


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ephemeris",type=Path,required=True)
    parser.add_argument("--eop",type=Path)
    parser.add_argument("--rounds",type=int,default=3)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--search-dir",type=Path,help="Каталог вариантов L1 и checkpoint поиска")
    parser.add_argument("--ground",choices=("none","separate","shared"),default="none")
    args = parser.parse_args()
    if args.rounds == 3 and args.ground == "none":
        project = local_project(args.ephemeris, args.eop)
    else:
        project = make_project(args.ephemeris, args.eop, rounds=args.rounds, ground_mode=args.ground)
    with MissionPlanner(project,run_directory=args.search_dir) as planner:
        plan,execution,measure,estimate = run_experiment(planner,project)
        print(plan.status,execution.success,len(measure.records),estimate.inference,estimate.metrics)
        if args.search_dir:
            front=search_bandwidth(planner,project)
            print("Варианты полосы и целевые показатели:",front.results["front"])
        if args.output:
            args.output.write_text(json.dumps({k:v.to_dict() for k,v in zip(
                ("plan","execution","measurements","estimate"),(plan,execution,measure,estimate))},ensure_ascii=False))


if __name__ == "__main__":
    main()
