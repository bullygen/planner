"""S03. Наземная РСДБ: три станции, четыре источника ICRF3 и оценка параметров вращения Земли.

Мир задаёт состав базы и окна наблюдений. GDS размещает сканы; модель антенн
проверяет наведение; ARIADNA даёт задержки и производные для оценки ПВЗ.
Координаты каталожные. Ошибки, механика приводов и prior в этом опыте учебные.
"""

import argparse
import json
from pathlib import Path
from runpy import run_path

from planner import MissionPlanner
from planner.world_source import load_world_project

variants = run_path(str(Path(__file__).with_name("variants.py")))
make_intent = variants["make_intent"]
make_world = variants["make_world"]
make_variant = variants["make_variant"]


def make_project(**options):
    if options:
        return make_variant(**options)
    return load_world_project(__file__, 'world.py')


def run_experiment(planner, project):
    """Один общий план; каждая базовая задержка формируется на исполненной паре."""
    world = project.get_item('network-world')
    # aps:region observations v2
    # aps:node program
    intent = planner.prepare(world)
    # aps:node schedule
    schedule = planner.schedule(intent)
    # aps:node check
    checked = planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node measure
    delays = planner.synthesize(execution, seed=42)
    # aps:node estimate
    solution = planner.infer(delays)
    # aps:end observations
    return checked, execution, delays, solution


def local_project(ephemeris, eop):
    """Подставить местные таблицы ARIADNA в редактируемый мир."""
    if eop is None:
        import ariadna_data
        eop = ariadna_data.catalogue_directory() / "EOPC04_14_IAU2000_62-now.cat"
    project = make_project()
    item = project.get_item("earth-rotation-session")
    delay = item.scenario.config["science"]["delay_model"]
    from planner.presets.geodesy import c04_orientation
    orientation, identity = c04_orientation(item.scenario.epoch_utc, eop)
    item.scenario.config["eop"] = orientation
    item.provenance["eop_sha256"] = identity["sha256"]
    del delay["file_refs"]
    delay["ephemeris_path"] = str(ephemeris.expanduser().resolve(strict=True))
    delay["eop_path"] = str(eop.expanduser().resolve(strict=True))
    return project


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ephemeris',type=Path,required=True)
    parser.add_argument('--eop',type=Path)
    parser.add_argument('--scans',type=int,default=8)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--stages',action='store_true')
    args=parser.parse_args()
    if args.scans == 8:
        project = local_project(args.ephemeris, args.eop)
    else:
        project = make_project(ephemeris_path=args.ephemeris, eop_path=args.eop, scan_count=args.scans)
    intent = project.get_item("earth-rotation-session")
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(intent.to_dict(),ensure_ascii=False))
    if args.stages:
        with MissionPlanner(project) as planner:
            values=run_experiment(planner,project)
        args.output.with_suffix('.stages.json').write_text(json.dumps({key:obj.to_dict() for key,obj in zip(
            ('plan','execution','measurements','estimate'),values,strict=True)},ensure_ascii=False))


if __name__ == "__main__":
    main()
