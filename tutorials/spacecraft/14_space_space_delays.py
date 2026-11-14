"""Общий опыт двух КА: SoapAdapter → орбиты → полная ARIADNA космос–космос.

Без --run создаются только входы. --run требует локальный JPL и EOP; никакой
замены задержек нет. Это короткий инженерный контроль, без модели шума,
калибровки, видностей, доставки записей или оценки научной точности.
"""
import argparse
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path

from mission_planner.domain import Action, ScheduleCandidate
from mission_planner.plugins.experiment.experiment_system import system_product
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.science.astrometry.ariadna_array import AriadnaArrayProgram


from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import Goals, MissionProject
from mission_planner.scenarios.composition import compose_experiment
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.spacecraft.system_program import attach_observing_instrument


def make_observing_system():
    """Подготовить один носитель, приёмник и новое наблюдение без запуска SOAP."""
    source = demo_intent(exposure_s=3.0, scan_count=1)
    # От учебной фабрики нужны физические условия. Программа задаётся ниже
    # единственный раз через observations, без второй спрятанной demo-цели.
    source.goals = Goals(name="no-observation-program")
    target = source.scenario.config["sources"][0]
    target.update(mode="point", priority=1.0, scientific_value=1.0, urgency=0.0)
    contract = {
        "roll_rad": 0.0,
        "pointing_tolerance_rad": 1e-4,
        "partial_science_allowed": False,
        "instrument": {
            "name": "synthetic-receiver",
            "provenance": {"synthetic": True},
            "exclusive_resources": ["receiver"],
            "additional_power_w": 2.0,
            "bands": ["GP2"],
            "recording_streams": [
                {
                    "sample_rate_hz": 1000.0,
                    "bits_per_sample": 2,
                    "streams": 1,
                    "representation": "real",
                    "group_fractions": [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                }
            ],
        },
    }
    source = attach_observing_instrument(
        source,
        instrument_id="receiver",
        title="Учебный приёмник",
        position_m=[0.0, 0.0, 0.0],
        quaternion_wxyz=[1.0, 0.0, 0.0, 0.0],
        observation_contract=contract,
    )
    source.name = "spacecraft-conditions"
    project = MissionProject(name="mounted-instrument")
    project.add_item(source)
    system = compose_experiment(
        "observing-program",
        system_id="spacecraft-observatory",
        epoch_utc=source.scenario.epoch_utc,
        horizon_s=source.scenario.horizon_s,
        components=[
            {"id": "body", "title": "Учебный аппарат", "kind": "spacecraft", "roles": ["carrier"]},
            {"id": "receiver", "title": "Приёмник", "kind": "receiver", "roles": ["instrument"]},
            {"id": "target", "title": "Учебный источник", "kind": "sky_source", "roles": ["target"]},
        ],
        model_bindings=[
            {"component_id": "body", "input_ref": source.name, "object_id": "spacecraft"},
            {"component_id": "receiver", "input_ref": source.name, "object_id": "instrument:receiver"},
            {
                "component_id": "target",
                "input_ref": source.name,
                "object_id": "source:" + target["source_id"],
            },
        ],
        mounts=[
            {
                "instrument_id": "receiver",
                "carrier_id": "body",
                "position_m": [0.0, 0.0, 0.0],
                "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
            }
        ],
        observations=[
            {
                "id": "record-signal",
                "target_id": "target",
                "instrument_ids": ["receiver"],
                "window_s": [3.0, 5.0],
                "duration_s": 2.0,
            }
        ],
    )
    project.add_item(system)
    return MissionPlanner(project), system


def make_experiment():
    """Две отдельные орбиты, один источник и общее двухсекундное наблюдение."""
    planner,original = make_observing_system()
    second = planner.project.get_item('spacecraft-conditions').clone()
    second.name = 'second-spacecraft'
    # Начальный X в публичном входе SOAP измеряется в km. Новая орбита дальше
    # рассчитывается полной моделью; здесь изменено только исходное условие.
    second.scenario.config['soap_payload']['spacecraft']['state_vector'][0] += 1.
    planner.project.add_item(second)
    value = deepcopy(original.data)
    for component in original.data['components']:
        if 'target' not in component['roles']:
            value['components'].append({**deepcopy(component),'id':'second-'+component['id']})
    for binding in original.data['model_bindings']:
        value['model_bindings'].append({**binding,'input_ref':second.name,
            'component_id':binding['component_id'] if binding['component_id']=='target' else 'second-'+binding['component_id']})
    value['mounts'].append({**deepcopy(value['mounts'][0]),'instrument_id':'second-receiver','carrier_id':'second-body'})
    value['observations'][0]['instrument_ids'].append('second-receiver')
    value['objectives']=[{'name':'observing_time','source':'planning','metric':'scheduled_time_s','direction':'max','unit':'s'}]
    system = system_product('space-space-program',value)
    planner.project.add_item(system)
    return planner,system


def calculate_delays(planner, system, *, ephemeris_path, eop_path):
    """Полный L3 для двух бортов и два вызова внешней модели без экстраполяции."""
    bound=planner.run_task(system,task='bind_experiment_system')
    program=planner.run_task(bound,task='compile_experiment_system')
    goal=program.goals.get('record-signal')
    action=Action(name=goal.name,goal_id=goal.name,target_id=goal.target_id,kind=goal.kind,
                  start_s=3.,duration_s=goal.duration_s,resources=goal.resources,parameters=goal.parameters)
    candidate=ScheduleCandidate(name='fixed-short-control',scenario=program.scenario,goals=program.goals,actions=[action])
    # Для этого контроля время задано явно. Структурный допуск не называется
    # физической приёмкой: оба реальных L3 вызываются следующей операцией.
    candidate=check_schedule(candidate,dynamics=False)
    execution=planner.simulate(candidate)
    if not execution.success:
        raise RuntimeError([row.to_dict() for row in execution.feedback.violations])
    configuration={'engine':'ariadna','stations':{},'orbit_frame':'GCRS','orbit_max_gap_s':5.,
        'ephemeris_path':str(ephemeris_path),'eop_path':str(eop_path),
        'block_s':.2,'sample_s':.1,'degree':3,'tropo':False}
    array=AriadnaArrayProgram.from_system(planner,execution,
        input_refs=['spacecraft-conditions','second-spacecraft'],
        observation_ids=['record-signal'],configuration=configuration)
    polynomials=array.calculate()
    baseline=array.baseline(polynomials,'target','spacecraft-conditions','second-spacecraft',4.)
    return execution,polynomials,baseline


def run_nominal(planner, system):
    """Общий GDS и два настоящих L3, затем обозначенный номинальный интерфейс L4."""
    from mission_planner.plugins.science_channels import read_channel_result
    run = planner.pipeline({
        'execution': {'operation':'run_task', 'obj':system, 'task':'evaluate_experiment_system'},
        'analysis': {'operation':'run_task', 'obj':'@execution', 'task':'analyze_execution_channels',
                     'channels':[{'channel_id':'nominal-ariadna', 'observation':'ariadna_nominal',
                                  'science':'workflow_science'}]},
    })
    report = read_channel_result(planner.materialize(run.output))
    assert report['source_execution_success'] and report['workflow_status'] == 'COMPLETE'
    assert report['channels'][0]['workflow_placeholder']
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',action='store_true')
    parser.add_argument('--nominal', action='store_true', help='Пройти L4 без вычисления научных задержек')
    parser.add_argument('--ephemeris',type=Path)
    parser.add_argument('--eop',type=Path)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    planner,system=make_experiment()
    if not args.run:
        print('Подготовлен общий состав:',system.name)
        return
    if args.nominal:
        if args.ephemeris is not None or args.eop is not None:
            parser.error('--nominal не использует научные файлы; выберите один из двух режимов')
        report = run_nominal(planner, system)
        print(json.dumps(report, ensure_ascii=False))
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
        return
    if args.ephemeris is None or args.eop is None:
        parser.error('--run требует --ephemeris и --eop')
    execution,polynomials,baseline=calculate_delays(planner,system,
        ephemeris_path=args.ephemeris,eop_path=args.eop)
    print('Два L3 подтвердили общее наблюдение:',execution.success)
    print('Разность станционных результатов ARIADNA, s:',baseline)
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(asdict(polynomials),ensure_ascii=False,indent=2)+'\n')


if __name__=='__main__':
    main()
