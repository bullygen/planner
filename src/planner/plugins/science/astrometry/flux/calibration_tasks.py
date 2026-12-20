"""Явное получение внешних calibration inputs для spacecraft/svlbi через MSB."""

from planner.domain import DataProduct, ExperimentIntent
from planner.errors import PlannerError
from planner.ports.operation import object_schema
from planner.ports.tasks import project_task
from planner.plugins.science.astrometry.flux.alma_flux import refresh_flux
from planner.plugins.science.data_products import CALIBRATION, require_product
from planner.storage.local_project_store import digest


@project_task("refresh_calibration_flux", (ExperimentIntent, DataProduct), (DataProduct,),
    parameters_schema=object_schema({'requests': {'type': 'array'}, 'timeout_s': {'type': 'number'},
        'allow_fallback': {'type': 'boolean'}}, required=('requests',), error_code='0042_ALMA_QUERY_INVALID'),
    input_format_variants={"DataProduct": (CALIBRATION,)})
def RefreshCalibrationFlux(context, obj, attributes):
    """Запросить у ALMA измерения потока и сохранить ответ."""
    # requests содержит source_name/date_utc/frequency_hz; сеть используется явно.
    if isinstance(obj, DataProduct):
        require_product(obj, CALIBRATION)
    elif obj.snapshot.domain not in {"spacecraft", "svlbi"}:
        raise PlannerError('2204_CALIBRATION_MODEL_INVALID', "Этот каталог предназначен для spacecraft/svlbi")
    snapshot = refresh_flux(**attributes)
    snapshot.provenance.update(parent_name=obj.name, parent_hash=digest(obj.to_dict()))
    return context.keep(snapshot)


@project_task("apply_calibration_flux", (DataProduct,), (DataProduct,),
    parameters_schema=object_schema({'snapshot_name': {'type': 'string'}, 'assignments': {'type': 'array'},
        'receiver_bands': {'type': 'object'}}, required=('snapshot_name', 'assignments', 'receiver_bands'),
        error_code='0195_CALIBRATION_UPDATE_INVALID'),
    input_format_variants={"DataProduct": (CALIBRATION,)})
def ApplyCalibrationFlux(context, obj, attributes):
    """Использовать сохранённое измерение ALMA в копии каталога без обращения к сети."""
    # snapshot_name и assignments явно связывают запись ALMA с source_id/band.
    from planner.plugins.science.astrometry.flux.calibration_updates import apply_flux_snapshot
    snapshot = context.planner.materialize(context.planner.project.get_item(attributes["snapshot_name"]))
    return context.keep(apply_flux_snapshot(context.planner.materialize(obj), snapshot, attributes["assignments"],
                                        receiver_bands=attributes['receiver_bands']))


@project_task("apply_calibration_catalogue", (ExperimentIntent,), (ExperimentIntent,),
    parameters_schema=object_schema({'catalogue_name': {'type': 'string'}}, required=('catalogue_name',),
        error_code='0195_CALIBRATION_UPDATE_INVALID'))
def ApplyCalibrationCatalogue(context, obj, attributes):
    """Выбрать каталог калибраторов для задачи spacecraft или svlbi."""
    # catalogue_name — объект того же проекта; исходные расписания сохраняются отдельно.
    from planner.plugins.science.astrometry.flux.calibration_updates import with_calibration_catalogue
    catalogue = context.planner.materialize(context.planner.project.get_item(attributes["catalogue_name"]))
    return context.keep(with_calibration_catalogue(context.planner.materialize(obj), catalogue))


TASKS = (RefreshCalibrationFlux, ApplyCalibrationFlux, ApplyCalibrationCatalogue)
