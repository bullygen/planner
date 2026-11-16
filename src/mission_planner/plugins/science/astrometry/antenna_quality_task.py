"""Read physical sky-coverage metadata without executing L4 again."""
from mission_planner.errors import PlannerError
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask


class AntennaQuality(ScenarioTask):
    """Малый каталог показателей антенной сети для выбора представления."""

    TASK = 'antenna_quality'
    PARAMETERS_SCHEMA = object_schema(error_code='REPORT_ARGUMENT_INVALID')
    RESULT_TYPES = (dict,)
    READ_ONLY = True

    def _read(self, obj, attributes):
        if attributes:
            raise PlannerError('REPORT_ARGUMENT_INVALID', 'Представление не принимает параметры')
        from mission_planner.plugins.science.astrometry.antenna_quality_view import quality_metadata
        subject = getattr(obj, 'science', None) or obj
        return quality_metadata(self.planner.materialize(subject))

    run_planevaluation = _read
    run_scienceevaluation = _read
    run_syntheticdataset = _read
