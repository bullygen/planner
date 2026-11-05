"""Spacecraft §32: экспорт через существующий общий run_task и read-only HTTP."""

from mission_planner.errors import PlannerError
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.scenarios.spacecraft.spacecraft_report import spacecraft_plan_report


class SpacecraftReport(ScenarioTask):
    """Экспорт сохранённой оценки КА; не запускает расчёт и не меняет проект."""

    TASK = 'spacecraft_report'
    READ_ONLY = True

    def run_planevaluation(self, obj, attributes):
        """Необязательный ансамбль обязан относиться к тому же hash плана."""
        if set(attributes) - {'ensemble_name'}:
            raise PlannerError('REPORT_ARGUMENT_INVALID', 'Допустим только ensemble_name')
        name = attributes.get('ensemble_name')
        if name is not None and (not isinstance(name, str) or not name):
            raise PlannerError('REPORT_ARGUMENT_INVALID', 'Нужно непустое имя сохранённого ансамбля')
        ensemble = self.planner.project.get_item(name) if name is not None else None
        return spacecraft_plan_report(obj, ensemble=ensemble,
                                      export_project_fingerprint=self.planner.project.fingerprint())
