"""Расширение антенного опыта через общий Python API приложения.

Показатель относится к размещённым сканам: это средняя длительность выбранных
видов действий, не фактическая экспозиция и не оценка научной чувствительности.
Импорт и фабрики создают только определения; run_example выполняет настоящий
короткий расчёт GDS и антенного исполнителя без научной генерации.
"""
import argparse
import json
from pathlib import Path

from mission_planner.app.extensions import ApplicationPlugin, ExampleTemplate
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import DataProduct, MissionProject
from mission_planner.domain.plans import require_checked
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.planning_metrics import schedule_metrics
from mission_planner.ports.tasks import ScenarioTask

METRIC = 'example_mean_scan_duration_s'


def mean_scan_duration(schedule):
    """Вернуть среднюю длительность выбранных действий в секундах.

    Выбор задаётся planning_metrics.action_kinds. Для чужого сценария или
    отсутствующего выбора возвращается пустой словарь; при нуле выбранных
    действий значение None сохраняет неопределённость среднего.
    """
    if schedule.scenario.scenario != 'antennaarray':
        return {}
    metrics = schedule_metrics(schedule)
    if not metrics:
        return {}
    count = metrics['scheduled_actions'][0]
    total = metrics['scheduled_time_s'][0]
    return {METRIC: (total / count if count else None, 's')}


class SummarizePlannedScans(ScenarioTask):
    """Сохранить длительности выбранных антенных сканов проверенного расписания."""

    TASK = 'example_planned_antenna_scans'

    def run_schedulecandidate(self, obj, attributes):
        """Вернуть DataProduct со средним, количеством и единицами; без L3/L4."""
        if attributes:
            raise PlannerError('TASK_ARGUMENTS_INVALID', 'Дополнительные параметры не предусмотрены')
        require_checked(obj)
        values = mean_scan_duration(obj)
        if not values:
            raise PlannerError('SCENARIO_INPUT', 'Нужно антенное расписание с выбором видов действий')
        metrics = schedule_metrics(obj)
        return self.keep(DataProduct(name='planned-scans', format_id='example-antenna-summary-1.0',
            data={'mean_duration_s': values[METRIC][0],
                  'scheduled_scans': metrics['scheduled_actions'][0],
                  'units': {'mean_duration_s': 's', 'scheduled_scans': '1'}},
            provenance={'schedule_name': obj.name, 'schedule_hash': obj.checked_hash,
                        'scope': 'planned actions; no scientific measurement'}))


def example_intent(*, seed=42, scan_count=1):
    """Создать учебный антенный вход с критерием этого расширения; не рассчитывать."""
    from mission_planner.scenarios.antenna.antennaarray import demo_intent
    intent = demo_intent(seed=seed, scan_count=scan_count)
    intent.scenario.config['planning_metrics'] = {
        'action_kinds': sorted({goal.kind for goal in intent.goals.get_items()})}
    intent.scenario.config['objectives'] = [
        {'name': 'mean_duration', 'source': 'planning', 'metric': METRIC,
         'direction': 'max', 'unit': 's'}]
    return intent


def application_plugin():
    """Объявить показатель, шаг отчёта и фабрику примера; движки остаются общими."""
    return ApplicationPlugin(name='example-antenna-statistics',
        tasks=(SummarizePlannedScans,), planning_metric_providers=(mean_scan_duration,),
        examples={'example-antenna-statistics': ExampleTemplate(
            title='Средняя длительность заданных антенных сканов', factory=example_intent,
            instruction='Учебные входы; scientific L4 выключен. Среднее относится к расписанию.')})


def run_example():
    """Рассчитать пример и вернуть (оценка, отчёт, планировщик)."""
    from mission_planner.scenarios.builtin import application_plugin as builtins
    intent = example_intent()
    project = MissionProject(name='antenna-extension-example')
    project.add_item(intent)
    planner = MissionPlanner(project, plugins=(builtins(), application_plugin()))
    evaluation = planner.evaluate(intent)
    if not evaluation.feasible:
        raise PlannerError('EXAMPLE_INFEASIBLE', 'Учебное расписание не подтверждено')
    report = planner.run_task(evaluation.schedule, task=SummarizePlannedScans.TASK)
    return evaluation, report, planner


def main():
    """Запустить малый опыт; необязательный --output сохраняет JSON отчёта."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    evaluation, report, _ = run_example()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'objectives': evaluation.objectives, 'report': report.data}, ensure_ascii=False))


if __name__ == '__main__':
    main()
