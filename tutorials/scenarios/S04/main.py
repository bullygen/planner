"""S04. Два бортовых радиометра наблюдают диск Солнца и доставляют измерения общей станции.

Скалярный сигнал в принятой полосе задан синтетической кривой. Корпуса проверяются
SOAP по собственным ограничениям и оба боковых прибора — по ориентации их креплений.
"""

import argparse
import json
from pathlib import Path
from runpy import run_path

from planner import MissionPlanner
from planner.world_source import load_world_project

variants = run_path(str(Path(__file__).with_name("variants.py")))
solar_response = variants["solar_response"]
make_variant = variants["make_variant"]


def make_project(**options):
    if options:
        return make_variant(**options)
    return load_world_project(__file__, 'world.py')


def run_experiment(planner,project):
    """Общий GDS и SOAP; у каждого солнечного прибора собственные измерения и результат обнаружения."""
    world=project.get_item("solar-world")
    # aps:region monitor v2
    # aps:node program
    intent = planner.prepare(world)
    # aps:node schedule
    schedule=planner.schedule(intent)
    # aps:node check
    checked=planner.check(schedule)
    # aps:node execute
    execution = planner.simulate(checked, seed=42)
    # aps:node measure
    measurements=planner.run_task(execution,task="synthesize_instrument",instrument_id="receiver",input_ref="transmitting-spacecraft",seed=42)
    # aps:node estimate
    events=planner.infer(measurements)
    # aps:node auxiliary
    auxiliary=planner.run_task(execution,task="synthesize_instrument",instrument_id="receiver",input_ref="second-spacecraft",seed=43)
    # aps:node auxiliary_events
    auxiliary_events=planner.infer(auxiliary)
    # aps:end monitor
    return checked,execution,measurements,events,auxiliary,auxiliary_events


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
