"""Antennaarray §§24–25: read-only MSB экспорт, без ресурсной модели КА."""

from mission_planner.scenarios.antenna.antenna_report import antenna_plan_report
from mission_planner.errors import PlannerError
from mission_planner.ports.tasks import ScenarioTask


class AntennaReport(ScenarioTask):
    """Единый отчёт из сохранённой оценки и явно выбранных результатов ансамблей."""

    TASK = 'antenna_report'
    READ_ONLY = True

    def run_planevaluation(self, obj, attributes):
        """Имена разрешаются только внутри проекта, без путей и загрузки payload."""
        if set(attributes) - {'ensemble_name', 'recovery_name', 'dataset_name', 'run_name', 'measurement_id'}:
            raise PlannerError('REPORT_ARGUMENT_INVALID', 'Допустимы ensemble_name, recovery_name, dataset_name, run_name, measurement_id')
        selected = {}
        for key in ('ensemble', 'recovery', 'dataset'):
            name = attributes.get(key + '_name')
            if name is not None:
                if not isinstance(name, str) or not name:
                    raise PlannerError('REPORT_ARGUMENT_INVALID', 'Нужно имя сохранённого результата')
                selected[key] = self.planner.project.get_item(name)
        from mission_planner.app.evaluation_measurements import select_measurement
        for key in ('run_name', 'measurement_id'):
            value = attributes.get(key)
            if value is not None and (not isinstance(value, str) or not value):
                raise PlannerError('REPORT_ARGUMENT_INVALID', 'Нужно непустое имя запуска или ID измерения')
        measurement, source = select_measurement(self.planner, obj, run_name=attributes.get('run_name'),
                                                 measurement_id=attributes.get('measurement_id'))
        return antenna_plan_report(obj, **selected, measurement=measurement, measurement_source=source,
                                   export_project_fingerprint=self.planner.project.fingerprint())


class AntennaQuality(ScenarioTask):
    """Малый каталог показателей антенной сети для выбора представления."""

    TASK = 'antenna_quality'
    READ_ONLY = True

    def _read(self, obj, attributes):
        if attributes:
            raise PlannerError('REPORT_ARGUMENT_INVALID', 'Представление не принимает параметры')
        from mission_planner.scenarios.antenna.antenna_quality_view import quality_metadata
        subject = getattr(obj, 'science', None) or obj
        return quality_metadata(self.planner.materialize(subject))

    run_planevaluation = _read
    run_scienceevaluation = _read
    run_syntheticdataset = _read
