"""КРСДБ §25: общий read-only run_task/HTTP экспорт, без новых MSB операций."""

from mission_planner.errors import PlannerError
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.scenarios.svlbi_report import svlbi_plan_report


class SvlbiReport(ScenarioTask):
    """Выбранная оценка и необязательный сохранённый ансамбль той же версии плана."""

    TASK = 'svlbi_report'
    READ_ONLY = True

    def run_planevaluation(self, obj, attributes):
        """Не материализовать telemetry, inference или samples ради отчёта."""
        if set(attributes) - {'ensemble_name'}:
            raise PlannerError('REPORT_ARGUMENT_INVALID', 'Допустим только ensemble_name')
        name = attributes.get('ensemble_name')
        if name is not None and (not isinstance(name, str) or not name):
            raise PlannerError('REPORT_ARGUMENT_INVALID', 'Нужно непустое имя сохранённого ансамбля')
        ensemble = self.planner.project.get_item(name) if name is not None else None
        return svlbi_plan_report(obj, ensemble=ensemble, export_project_fingerprint=self.planner.project.fingerprint())
