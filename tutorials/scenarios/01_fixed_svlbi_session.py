"""Фиксированный КРСДБ-сеанс и Single Dish в общей программе SOAP.

Учебный короткий сеанс с синтетическими станциями/приёмником/небом. Пример
проверяет композицию и исполнение; не выдаёт её за 2–3-дневную flight программу.
По умолчанию L4 выключен. Для раздельной научной обработки передайте два
ExperimentIntent через --mission-intent и --session-intent с явными L4;
космической РСДБ нужна полная ARIADNA. Начало сеанса — на 10 s позже миссии.
"""

import argparse
import json
from pathlib import Path

from astropy.time import Time, TimeDelta

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import ExperimentIntent, MissionProject, TimeWindow
from mission_planner.domain.hierarchy import node_hash
from mission_planner.domain.plans import require_checked
from mission_planner.operations.workflow import configured_science
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent as sd_intent
from mission_planner.scenarios.svlbi import demo_intent as svlbi_intent, demo_resources


def example_inputs():
    """Один текущий fixed сеанс и одно SD окно; следующий сеанс ещё в будущем."""
    mission = sd_intent(exposure_s=1200., scan_count=1)
    mission.name = 'mission-program'
    mission.scenario.horizon_s = 2000.
    mission.scenario.config['resources'] = demo_resources(2000.)
    mission.scenario.config['transition']['idle_hold_parameters'] = {'additional_power_w': 20.}
    mission.goals.get_items()[0].windows = [TimeWindow(name='science', start_s=80., end_s=1280.)]
    mission.scenario.config['fixed_svlbi_sessions'] = [
        {'session_id': 'session-one', 'mission_year': 1, 'start_s': 10., 'end_s': 62., 'locked': True},
        {'session_id': 'session-two', 'mission_year': 1, 'start_s': 1800., 'end_s': 1900., 'locked': True}]
    intent = svlbi_intent(scan_count=3)
    intent.scenario.epoch_utc = (Time(mission.scenario.epoch_utc) + TimeDelta(10., format='sec')).utc.isot + 'Z'
    intent.scenario.config['transition']['idle_hold_parameters'] = {'additional_power_w': 20.}
    return mission, intent


def main(output, *, mission=None, session=None):
    """Исполнить общий план; научную обработку выполнять только по выбранным L4."""
    if (mission is None) != (session is None):
        raise ValueError('Передайте оба входа: миссию и КРСДБ-сеанс')
    mission, intent = example_inputs() if mission is None else (mission.clone(), session.clone())
    if abs((Time(intent.scenario.epoch_utc)-Time(mission.scenario.epoch_utc)).to_value('sec')-10.) > 1e-6:
        raise ValueError('Этот пример требует начала сеанса на 10 s позже начала миссии')
    project = MissionProject(name='fixed-session-example')
    project.add_item(mission)
    project.add_item(intent)
    planner = MissionPlanner(project)
    _, mission_science = configured_science(planner.registry, mission.scenario)
    _, session_science = configured_science(planner.registry, intent.scenario)
    if (mission_science is None) != (session_science is None):
        raise ValueError('Для научной ветви примера задайте L4 в обоих входах')
    source = planner.schedule(intent)
    require_checked(source)
    imported = planner.run_task(mission, source_schedule_name=source.name, session_id='session-one', task='import_fixed_session')
    allocation = planner.run_task(imported, windows=[{'window_id': 'sd-window', 'mission_year': 1, 'campaign_id': 'cold',
        'start_s': 70., 'end_s': 1300., 'quantum_s': 1., 'allowed_modes': ['point']}], task='allocate_mission')
    progress = planner.run_task(allocation, task='refine_mission')
    require_checked(progress.schedule)
    execution = planner.simulate(progress.schedule)
    if not execution.success:
        raise RuntimeError([v.to_dict() for v in execution.feedback.violations])
    science = image = None
    if session_science is not None:
        data = planner.synthesize(execution)
        science = planner.infer(data)
        image = planner.run_task(data, session_id='session-one', task='infer_session')
        assert science.metrics['completed_goals'] == 1
        assert science.metrics['svlbi:session-one:observations'] > 0
        assert image.metrics == science.inference['svlbi_sessions']['session-one']['metrics']
    assert node_hash(imported.blocks[0].node) == node_hash(progress.schedule.blocks[0].node)
    result = {'status': progress.schedule.status, 'native_success': execution.success,
        'metrics': science.metrics if science is not None else None,
        'fidelity': science.fidelity if science is not None else None,
        'science_enabled': science is not None,
        'fixed_start_s': progress.schedule.blocks[0].start_s,
        'fixed_node_hash': node_hash(progress.schedule.blocks[0].node),
        'source_schedule_hash': source.checked_hash,
        'epoch_offset_s': 10., 'executed_actions': [a.name for a in execution.executed_actions],
        'resources': execution.final_state['resources'], 'soap_result': execution.provenance['soap_result'],
        'image_result': image.name if image is not None else None, 'msb_journal_entries': len(planner.journal.entries),
        'applicability': ['synthetic short SVLBI session and 1200 s Single Dish',
                          'shared mission SOAP/resources, separate L4 science contexts',
                          'not a full year or flight-calibrated 2-3 day session']}
    output.parent.mkdir(parents=True, exist_ok=True)
    project_file = output.with_suffix('.project.json')
    project_file.write_text(json.dumps(project.to_dict(), ensure_ascii=False))
    result['project_file'] = str(project_file)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps({k: result[k] for k in ('status', 'native_success', 'metrics')}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('build/certification/fixed-svlbi-native.json'))
    parser.add_argument('--mission-intent', type=Path, help='JSON ExperimentIntent миссии')
    parser.add_argument('--session-intent', type=Path, help='JSON ExperimentIntent КРСДБ-сеанса')
    args = parser.parse_args()
    main(args.output,
         mission=ExperimentIntent.from_dict(json.loads(args.mission_intent.read_text())) if args.mission_intent else None,
         session=ExperimentIntent.from_dict(json.loads(args.session_intent.read_text())) if args.session_intent else None)
