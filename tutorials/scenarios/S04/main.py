"""S04. Два бортовых радиометра наблюдают диск Солнца и доставляют измерения общей станции.

Скалярный сигнал в принятой полосе задан синтетической кривой. Корпуса проверяются
SOAP по собственным ограничениям и оба боковых прибора — по ориентации их креплений.
"""

import argparse
import json
from pathlib import Path

from planner import MissionPlanner
from planner.client.study import world_input
from planner.program_source import experiment
from planner.world_source import load_world_project

from copy import deepcopy
from planner.errors import PlannerError
from planner.presets.tracking import delivery_order, set_session_horizon


def make_project(**options):
    if options:
        return make_variant(**options)
    return load_world_project(__file__, 'world.py')


def make_variant(*, rounds):
    """Продлить или ограничить текущую кривую и заявки по числу циклов."""
    if type(rounds) is not int or rounds < 2:
        raise PlannerError('EXAMPLE_ROUNDS_INVALID', 'Программе необходимы хотя бы два цикла')
    project = make_project()
    world = world_input(project).data
    horizon = 82. + 20. * (rounds - 1)
    set_session_horizon(project, world, horizon)
    for component in ('body', 'second-body'):
        instruments = world_input(project, component).scenario.config['system_instruments']
        solar = instruments['receiver']['measurement_model']['science_config']['solar']
        context = solar['context']
        context['end_s'] = horizon
        context['events'] = [e for e in context['events'] if e['end_s'] <= horizon]
        parts = solar['source_model']['signal_segments']
        parts[:] = [p for p in parts if p['start_s'] < horizon]
        parts[-1]['end_s'] = horizon
    for field in ('observations', 'transfers'):
        rows = world[field]
        del rows[2 * rounds:]
        while len(rows) < 2 * rounds:
            row = deepcopy(rows[-2])
            row['id'] = row['id'].rsplit('-', 1)[0] + '-' + str(len(rows)//2 + 1)
            if field == 'transfers':
                row['observation_ids'] = [row['id'].removeprefix('send-')]
                row['deadline_s'] += 20.
            rows.append(row)
    world['constraints'] = delivery_order(world)
    return project


@experiment('solar-monitoring')
def run_experiment(planner,project):
    """Общий GDS и SOAP; у каждого солнечного прибора собственные измерения и результат обнаружения."""
    world=project.get_item("solar-world")
    program = planner.prepare(world)
    schedule=planner.schedule(program)
    check=planner.check(schedule)
    execute = planner.simulate(check, seed=42)
    measure=planner.run_task(execute,task="synthesize_instrument",instrument_id="receiver",input_ref="transmitting-spacecraft",seed=42)
    estimate=planner.infer(measure)
    auxiliary=planner.run_task(execute,task="synthesize_instrument",instrument_id="receiver",input_ref="second-spacecraft",seed=43)
    auxiliary_events=planner.infer(auxiliary)
    return check,execute,measure,estimate,auxiliary,auxiliary_events


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds",type=int,default=5)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    project=make_project() if args.rounds == 5 else make_project(rounds=args.rounds)
    with MissionPlanner(project) as planner:
        values=run_experiment(planner,project)
    for dataset,result in (values[2:4], values[4:6]):
        print(dataset.provenance["instrument_measurement"]["input_ref"],len(dataset.records),result.metrics)
    if args.output:
        args.output.write_text(json.dumps({k:v.to_dict() for k,v in zip(
            ("plan","execution","measurements","estimate","auxiliary","auxiliary_events"),values,strict=True)},ensure_ascii=False))


if __name__ == "__main__":
    main()
