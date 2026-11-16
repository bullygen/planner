"""Read measured computational costs for any experiment, without prescribing its report."""
from copy import deepcopy
import math

from mission_planner.app.evaluation_measurements import SCHEMA, select_measurement
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.ports.execution_measurements import STAGES
from mission_planner.ports.operation import object_schema
from mission_planner.ports.tasks import ScenarioTask


def validate_measurement(measurement, evaluation):
    """Verify the saved calculation identity and measured counters; unknowns remain None."""
    if measurement is None:
        return
    if (not isinstance(measurement, dict) or measurement.get('schema') != SCHEMA
            or measurement.get('evaluation_ref') != evaluation.name
            or measurement.get('schedule_hash') != schedule_hash(evaluation.schedule)
            or measurement.get('request_completed') is not True):
        raise PlannerError('REPORT_SOURCE_MISMATCH', 'Измерение относится к другой версии расчёта')
    seconds = measurement.get('planning_wall_time_s')
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
        raise PlannerError('REPORT_MEASUREMENT_INVALID', 'Нужно измеренное неотрицательное время')
    for key in STAGES:
        value = measurement.get(key)
        if value is not None and (type(value) is not int or value < 0
                or measurement.get('counter_support', {}).get(key) is not True):
            raise PlannerError('REPORT_MEASUREMENT_INVALID', 'Нужен поддерживаемый неотрицательный счётчик')


class EvaluationMeasurements(ScenarioTask):
    """Read computational counters and their origin; no domain-specific report or new run."""
    TASK = 'evaluation_measurements'
    READ_ONLY = True
    PARAMETERS_SCHEMA = object_schema({key: {'type': ['string', 'null'], 'minLength': 1}
        for key in ('run_name', 'measurement_id')}, error_code='REPORT_ARGUMENT_INVALID')
    RESULT_TYPES = (dict,)
    RESULT_SCHEMA = object_schema({'measurement': {'type': ['object', 'null']}, 'source': {'type': 'object'}},
                                  required=('measurement', 'source'))

    def run_planevaluation(self, obj, attributes):
        measurement, source = select_measurement(self.planner, obj, **attributes)
        validate_measurement(measurement, obj)
        return {'measurement': deepcopy(measurement), 'source': deepcopy(source)}
