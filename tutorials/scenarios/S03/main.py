"""S03. Наземная РСДБ: три станции, четыре источника ICRF3 и оценка параметров вращения Земли.

Мир задаёт состав базы и окна наблюдений. GDS размещает сканы; модель антенн
проверяет наведение; ARIADNA даёт задержки и производные для оценки ПВЗ.
Координаты каталожные. Ошибки, механика приводов и prior в этом опыте учебные.
"""

import argparse
import json
from pathlib import Path

from planner.client.study import observation_results, world_input
from planner.program_source import experiment
from planner.world_source import load_world_project

from planner.domain import Goals
from planner.errors import PlannerError
from planner.presets.geodesy import c04_orientation


def make_project(**options):
    if options:
        return make_variant(**options)
    return load_world_project(__file__, 'world.py')


def make_variant(ephemeris_path=None, eop_path=None, *, file_refs=None, scan_count=None, seed=None):
    """Повторить обход источников из мира, сохранив свойства станций и приёмников."""
    project = make_project()
    world = world_input(project).data
    item = world_input(project, 'BADARY')
    scene = item.scenario
    config = scene.config
    if seed is not None:
        item.seed = scene.seed = seed
    if scan_count is not None:
        if type(scan_count) is not int or scan_count < 1:
            raise PlannerError('EXAMPLE_SCAN_COUNT', 'Число сканов должно быть положительным целым')
        scans = world['observations']
        scene.horizon_s = world['horizon_s'] = world['horizon_s'] / len(scans) * scan_count
        goals = Goals(name=item.goals.name)
        world['observations'] = []
        for i in range(scan_count):
            scan = scans[i % len(scans)]
            goal = item.goals.get(scan['id']).clone()
            goal.name = f'scan-{i + 1}'
            goals.add(goal)
            world['observations'].append(dict(scan, id=goal.name))
        item.goals = goals
    if ephemeris_path is not None or file_refs is not None:
        if eop_path is None:
            import ariadna_data
            eop_path = ariadna_data.catalogue_directory() / 'EOPC04_14_IAU2000_62-now.cat'
        config['eop'], identity = c04_orientation(scene.epoch_utc, eop_path, file_refs=file_refs)
        item.provenance['eop_sha256'] = identity['sha256']
        delay = config['science']['delay_model']
        if file_refs is not None:
            if ephemeris_path is not None:
                raise PlannerError('EXAMPLE_FILE_SOURCE', 'Укажите один комплект входов ARIADNA')
            delay['file_refs'] = file_refs
        else:
            delay.pop('file_refs', None)
            delay['ephemeris_path'] = str(Path(ephemeris_path).expanduser().resolve(strict=True))
            delay['eop_path'] = str(Path(eop_path).expanduser().resolve(strict=True))
    return project


def make_intent(*args, **options):
    return world_input(make_variant(*args, **options), 'BADARY')


@experiment('network-delays')
def run_experiment(planner, project):
    """Один общий план; каждая базовая задержка формируется на исполненной паре."""
    world = project.get_item("network-world")
    program = planner.prepare(world)
    schedule = planner.schedule(program)
    check = planner.check(schedule)
    execute = planner.simulate(check, seed=42)
    measure = planner.synthesize(execute, seed=42)
    estimate = planner.infer(measure)
    return check, execute, measure, estimate


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ephemeris',type=Path,required=True)
    parser.add_argument('--eop',type=Path)
    parser.add_argument('--scans',type=int, help='Число сканов вместо заданного в мире')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--stages',action='store_true')
    args=parser.parse_args()
    project = make_variant(args.ephemeris, args.eop, scan_count=args.scans)
    intent = world_input(project, 'BADARY')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(intent.to_dict(),ensure_ascii=False))
    if args.stages:
        result = observation_results(project, run_experiment)
        args.output.with_suffix('.stages.json').write_text(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
