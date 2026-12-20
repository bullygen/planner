"""Расширение антенного опыта через общий Python API приложения.

Показатель относится к размещённым сканам: это средняя длительность выбранных
видов действий, не фактическая экспозиция и не оценка научной чувствительности.
Импорт и фабрики создают только определения; run_example выполняет настоящий
короткий расчёт GDS и антенного исполнителя без научной генерации.
"""
import argparse
import json
from pathlib import Path

from planner.runtime.extensions import ApplicationPlugin
from planner import MissionPlanner
from planner.domain import DataProduct, MissionProject
from planner.domain.plans import require_checked
from planner.errors import PlannerError
from planner.integration import ProjectTask, object_schema
from planner.plugins.scheduler.planning_metrics import schedule_metrics

METRIC = 'example_mean_scan_duration_s'
from planner.presets.antenna import build_antenna_input


def mean_scan_duration(schedule):
    """Вернуть среднюю длительность выбранных действий в секундах.

    Выбор задаётся planning_metrics.action_kinds. Для чужого сценария или
    отсутствующего выбора возвращается пустой словарь; при нуле выбранных
    действий значение None сохраняет неопределённость среднего.
    """
    if schedule.snapshot.domain != 'antennaarray':
        return {}
    metrics = schedule_metrics(schedule)
    if not metrics:
        return {}
    count = metrics['scheduled_actions'][0]
    total = metrics['scheduled_time_s'][0]
    return {METRIC: (total / count if count else None, 's')}


class SummarizePlannedScans(ProjectTask):
    """Сохранить длительности выбранных антенных сканов проверенного расписания."""

    TASK = 'example_planned_antenna_scans'
    PARAMETERS_SCHEMA = object_schema(error_code='1818_TASK_ARGUMENTS_INVALID')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = ('example-antenna-summary-1.0',)

    def run_schedulecandidate(self, obj, attributes):
        """Вернуть DataProduct со средним, количеством и единицами; без L3/L4."""
        require_checked(obj)
        values = mean_scan_duration(obj)
        if not values:
            raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Выберите антенное расписание и задайте planning_metrics.action_kinds', field='planning_metrics.action_kinds')
        metrics = schedule_metrics(obj)
        return self.keep(DataProduct(name='planned-scans', format_id='example-antenna-summary-1.0',
            data={'mean_duration_s': values[METRIC][0],
                  'scheduled_scans': metrics['scheduled_actions'][0],
                  'units': {'mean_duration_s': 's', 'scheduled_scans': '1'}},
            provenance={'schedule_name': obj.name, 'schedule_hash': obj.checked_hash,
                        'scope': 'planned actions; no scientific measurement'}))


def example_intent(*, seed=42, scan_count=1):
    """Создать учебный антенный вход с критерием этого расширения; не рассчитывать."""
    intent = build_antenna_input(seed=seed, scan_count=scan_count)
    intent.snapshot.config['planning_metrics'] = {
        'action_kinds': sorted({goal.kind for goal in intent.goals.get_items()})}
    intent.snapshot.config['objectives'] = [
        {'name': 'mean_duration', 'source': 'planning', 'metric': METRIC,
         'direction': 'max', 'unit': 's'}]
    return intent


def application_plugin():
    """Объявить показатель и шаг отчёта; физический вход пользователь задаёт отдельно."""
    return ApplicationPlugin(name='example-antenna-statistics',
        tasks=(SummarizePlannedScans,), planning_metric_providers=(mean_scan_duration,))


def run_example():
    """Рассчитать пример и вернуть (оценка, отчёт, планировщик)."""
    from planner.plugins.builtin import application_plugin as builtins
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
