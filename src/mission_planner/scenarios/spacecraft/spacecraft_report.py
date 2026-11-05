"""Spacecraft §32: сохранённый план, научные компоненты и ресурсы КА.

Сводка читает существующие L3/L4 результаты. Completion proxy сохраняет
свою применимость; КРСДБ-компоненты смешанной миссии не складываются с ним.
"""

from functools import partial
import math

from mission_planner.errors import PlannerError
from mission_planner.physics.units import convert_value
from mission_planner.scenarios.spacecraft.spacecraft_report_common import FINAL
from mission_planner.scenarios.spacecraft.spacecraft_report_common import SUMMARY
from mission_planner.scenarios.spacecraft.spacecraft_report_common import record_value
from mission_planner.scenarios.spacecraft.spacecraft_report_common import space_segment_report


def spacecraft_plan_report(evaluation, *, ensemble=None, export_project_fingerprint=None):
    """Вернуть spacecraft-plan-result-1.0 без запуска движков и чтения blobs."""
    report = space_segment_report(evaluation, scenario_name='spacecraft',
        schema_version='spacecraft-plan-result-1.0', ensemble=ensemble,
        export_project_fingerprint=export_project_fingerprint,
        resource_summary=SUMMARY | {'fuel': {
            'used_kg': ('fuel_used_kg', 'kg'),
            'minimum_reserve_margin_kg': ('minimum_propellant_reserve_margin_kg', 'kg')}},
        resource_final=FINAL | {'fuel': {'final_propellant_kg': ('propellant_kg', 'kg', False)}})
    record = partial(record_value, report['metric_units'], report['metric_provenance'])
    science, twin, schedule = evaluation.science, evaluation.twin, evaluation.schedule
    metrics = science.metrics if science else {}
    units = science.metric_units if science else {}
    summary = {}
    for name, key in (('science_value', 'scientific_value'),
                      ('mandatory_completion_fraction', 'mandatory_completion_fraction'),
                      ('too_completion_fraction', 'too_completion_fraction')):
        value = record('summary.' + name, metrics.get(key), units.get(key), '1',
                       'science.metrics.' + key,
                       reason='L4 не сохранил компоненту либо соответствующий класс целей пуст')
        if value is not None and (value < 0 or name.endswith('_fraction') and value > 1):
            raise PlannerError('REPORT_VALUE_INVALID', 'Недопустимая научная компонента', field=name)
        summary[name] = value
    idle = twin.metrics.get('idle_time_s') if twin else None
    fraction = None
    if idle is not None:
        idle = convert_value(idle, twin.metric_units.get('idle_time_s'), 's', field='idle_time_s')
        horizon = schedule.scenario.horizon_s
        if not math.isfinite(horizon) or horizon <= 0 or not 0 <= idle <= horizon:
            raise PlannerError('REPORT_VALUE_INVALID', 'Простой должен лежать внутри положительного горизонта')
        fraction = idle / horizon
    summary['idle_fraction'] = record('summary.idle_fraction', fraction, '1', '1',
        'twin.metrics.idle_time_s / schedule.scenario.horizon_s',
        reason='Нет сводки простоя подтверждённого L3')
    report['summary'] = summary
    from mission_planner.scenarios.spacecraft.spacecraft_catalogue_identity import catalogue_report
    report['catalogue_ref'], report['run_metadata']['catalogue'] = catalogue_report(schedule)
    return report
