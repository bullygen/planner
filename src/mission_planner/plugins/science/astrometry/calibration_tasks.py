"""Явное получение внешних calibration inputs для spacecraft/svlbi через MSB."""

from typing import ClassVar

from mission_planner.domain import DataProduct, ExperimentIntent
from mission_planner.errors import PlannerError
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.plugins.science.astrometry.alma_flux import refresh_flux
from mission_planner.storage.local_project_store import digest


class RefreshCalibrationFlux(ScenarioTask):
    """Получить новую версию ALMA flux; существующие intent/catalogue сохраняются."""

    TASK = "refresh_calibration_flux"
    PARAMETERS_SCHEMA = object_schema({'requests': {'type': 'array'}, 'timeout_s': {'type': 'number'},
        'allow_fallback': {'type': 'boolean'}}, required=('requests',), error_code='ALMA_QUERY_INVALID')
    RESULT_TYPES = (DataProduct,)
    INPUT_FORMATS: ClassVar = {"dataproduct": ("calibration-catalogue-1.0",)}

    def run_experimentintent(self, obj, attributes):
        """requests содержит source_name/date_utc/frequency_hz; сеть используется явно."""
        if obj.scenario.scenario not in {"spacecraft", "svlbi"}:
            raise PlannerError("CALIBRATION_SCENARIO_INVALID", "Этот каталог предназначен для spacecraft/svlbi")
        return self._refresh(obj, attributes)

    def run_dataproduct(self, obj, attributes):
        """Версия ответа сохраняет ссылку на исходный каталог, не обновляя его качество по догадке."""
        from mission_planner.plugins.science.data_products import CALIBRATION, require_product
        require_product(obj, CALIBRATION)
        return self._refresh(obj, attributes)

    def _refresh(self, obj, attributes):
        if "requests" not in attributes:
            raise PlannerError("ALMA_QUERY_INVALID", "Укажите requests: источник, UTC дата и частота Hz")
        snapshot = refresh_flux(attributes["requests"], timeout_s=attributes.get("timeout_s", 30.),
                                allow_fallback=attributes.get("allow_fallback", False))
        snapshot.provenance.update(parent_name=obj.name, parent_hash=digest(obj.to_dict()))
        return self.keep(snapshot)


class ApplyCalibrationFlux(ScenarioTask):
    """Применить сохранённый ответ ALMA к новой версии каталога без сетевого запроса."""

    TASK = "apply_calibration_flux"
    PARAMETERS_SCHEMA = object_schema({'snapshot_name': {'type': 'string'}, 'assignments': {'type': 'array'},
        'receiver_bands': {'type': 'object'}}, required=('snapshot_name', 'assignments', 'receiver_bands'),
        error_code='CALIBRATION_UPDATE_INVALID')
    RESULT_TYPES = (DataProduct,)
    INPUT_FORMATS: ClassVar = {"dataproduct": ("calibration-catalogue-1.0",)}

    def run_dataproduct(self, obj, attributes):
        """snapshot_name и assignments явно связывают запись ALMA с source_id/band."""
        from mission_planner.plugins.science.astrometry.calibration_updates import apply_flux_snapshot
        if any(key not in attributes for key in ('snapshot_name', 'assignments', 'receiver_bands')):
            raise PlannerError("CALIBRATION_UPDATE_INVALID", "Укажите snapshot_name, assignments и receiver_bands из конфигурации прибора")
        snapshot = self.planner.materialize(self.planner.project.get_item(attributes["snapshot_name"]))
        return self.keep(apply_flux_snapshot(self.planner.materialize(obj), snapshot, attributes["assignments"],
                                            receiver_bands=attributes['receiver_bands']))


class ApplyCalibrationCatalogue(ScenarioTask):
    """Подключить версию каталога к новой задаче spacecraft/svlbi."""

    TASK = "apply_calibration_catalogue"
    PARAMETERS_SCHEMA = object_schema({'catalogue_name': {'type': 'string'}}, required=('catalogue_name',),
        error_code='CALIBRATION_UPDATE_INVALID')
    RESULT_TYPES = (ExperimentIntent,)

    def run_experimentintent(self, obj, attributes):
        """catalogue_name — объект того же проекта; исходные расписания сохраняются отдельно."""
        from mission_planner.plugins.science.astrometry.calibration_updates import with_calibration_catalogue
        if "catalogue_name" not in attributes:
            raise PlannerError("CALIBRATION_UPDATE_INVALID", "Укажите catalogue_name")
        catalogue = self.planner.materialize(self.planner.project.get_item(attributes["catalogue_name"]))
        return self.keep(with_calibration_catalogue(self.planner.materialize(obj), catalogue))


TASKS = (RefreshCalibrationFlux, ApplyCalibrationFlux, ApplyCalibrationCatalogue)
