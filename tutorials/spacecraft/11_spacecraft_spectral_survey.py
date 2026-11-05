"""Spacecraft: 24 точки за 4–8 h, сравнение native slew и перенос целого блока.

python tutorials/spacecraft/11_spacecraft_spectral_survey.py --output build/certification/survey-native.json
Нужен закреплённый SOAP. Координаты, экспозиции и аппаратура явно учебные.
Каждая проба повторяет причинный prefix; выполнение занимает несколько минут.
L4 подтверждает экспозиции, не спектральную чувствительность реального прибора.
"""

import argparse
import json
import time
from pathlib import Path

from mission_planner.plugins.twin.spacecraft.soap_adapter import SoapSimulator
from soap_adapter.cache import CachedSoapSimulator
from mission_planner.domain import MissionProject
from mission_planner.domain.plans import insert_block, move_block, require_checked
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
from mission_planner.scenarios.spacecraft.spacecraft_mission import plan_spectral_survey
from mission_planner.scenarios.spacecraft.spacecraft_mission import spectral_survey_block
from mission_planner.scenarios.spacecraft.spacecraft_surveys import demo_survey_inputs

class NativeSurveyRecorder:
    """Сохраняет receipts настоящего SOAP, не подменяя длительность или состояние."""

    def __init__(self, progress_path, cache_directory):
        self.simulator = CachedSoapSimulator(SoapSimulator(auto_update=False), cache_directory)
        self.twin, self.probes, self.progress_path = SoapTwin(self.simulator), [], progress_path

    def simulate_nominal(self, schedule, seed=42):
        start = time.monotonic()
        result = self.twin.simulate_nominal(schedule, seed)
        row = {'probe': len(self.probes) + 1, 'seed': seed, 'horizon_s': schedule.scenario.horizon_s,
               'actions': len(schedule.actions), 'success': result.success, 'elapsed_s': time.monotonic() - start,
               'violations': sorted({v.code for v in result.feedback.violations}),
               'native_cache_hit': self.simulator.last_hit,
               'run_id': result.provenance['soap_result']['run_id']}
        self.probes.append(row)
        with self.progress_path.open('a') as stream:
            stream.write(json.dumps(row) + '\n')
        print(json.dumps(row), flush=True)
        return result


def main(output, *, cache_directory=None):
    """Все рестарты, финальное исполнение и сдвинутый блок проверяются отдельно."""
    output.parent.mkdir(parents=True, exist_ok=True)
    progress_path = output.with_suffix('.probes.jsonl')
    if progress_path.exists():
        raise FileExistsError(f'Сохраните прежний журнал или выберите другой output: {progress_path}')
    mission, survey, initial = demo_survey_inputs()
    cache_directory = cache_directory or output.parent / 'survey-soap-cache'
    recorder = NativeSurveyRecorder(progress_path, cache_directory)
    started = time.monotonic()
    plan = plan_spectral_survey(mission, survey, restarts=2, initial_starts_s=initial, spacecraft_twin=recorder)
    require_checked(plan)
    # Поиск может прочитать проверенные native артефакты. Финальные selected
    # rollout и перенос выполняются заново независимо от cache.
    recorder.simulator.enabled = False
    execution = recorder.simulate_nominal(plan)
    assert execution.success
    dataset = SingleDishObservationEngine().generate(execution)
    science = SingleDishScienceEngine().infer(dataset)
    assert science.metrics['completion_by_survey'][survey.name]['completed_points'] == 24
    block = spectral_survey_block(plan, survey.name, start_s=0., end_s=18000.)
    # В MSB имена уникальны для всех типов: intent и его готовый шаблон
    # должны быть разными объектами проекта.
    block.name = survey.name + '-block'
    inserted = insert_block(mission, block, 0., {}, name='survey-block-plan')
    moved = move_block(inserted, block.name, 10., {}, name='survey-shifted')
    checked = check_schedule(moved, dynamics=True, spacecraft_twin=recorder)
    require_checked(checked)
    resources = execution.final_state['resources']
    receipt = {'status': plan.status, 'twin_success': execution.success, 'elapsed_s': time.monotonic() - started,
               'survey_search': plan.diagnostics['survey_search'], 'science_metrics': science.metrics,
               'science_fidelity': science.fidelity, 'block_duration_s': block.contract.duration['nominal'],
               'point_count': len(block.children), 'shifted_block_status': checked.status,
               'block_shift_s': 10., 'final_resources': resources, 'probes': recorder.probes,
               'soap_result': execution.provenance['soap_result'],
               'native_cache': {'directory': str(cache_directory), 'hits': recorder.simulator.hits,
                                'misses': recorder.simulator.misses, 'final_checks_fresh': True},
               'actions': [{'goal_id': a.goal_id, 'kind': a.kind, 'start_s': a.start_s, 'duration_s': a.duration_s}
                           for a in sorted(plan.actions, key=lambda a: a.start_s)],
               'applicability': ['synthetic 24-point field; not full mission catalogue',
                                 'sampled SOAP pointing and explicit resource coefficients',
                                 'exposure completion; no spectral sensitivity model']}
    project = MissionProject(name='native-survey')
    for item in (mission, survey, plan, execution, dataset, science, block, checked):
        project.add_item(item)
    project_path = output.with_suffix('.project.json')
    project_path.write_text(json.dumps(project.to_dict(), ensure_ascii=False))
    receipt['project_file'] = str(project_path)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2))
    print(json.dumps({'output': str(output), 'status': plan.status, 'completed_points': 24,
                      'block_duration_s': receipt['block_duration_s'], 'elapsed_s': receipt['elapsed_s']}), flush=True)
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('build/certification/survey-native.json'))
    parser.add_argument('--write-inputs', type=Path, help='Только сохранить intent.json и attributes.json для MSB worker')
    parser.add_argument('--cache-directory', type=Path, help='Cache проверенных native артефактов между попытками')
    args = parser.parse_args()
    if args.write_inputs:
        args.write_inputs.mkdir(parents=True, exist_ok=True)
        _, survey, initial = demo_survey_inputs()
        (args.write_inputs / 'intent.json').write_text(json.dumps(survey.to_dict(), ensure_ascii=False, indent=2))
        (args.write_inputs / 'attributes.json').write_text(json.dumps({'restarts': 2, 'initial_starts_s': initial}, indent=2))
    else:
        main(args.output, cache_directory=args.cache_directory)
