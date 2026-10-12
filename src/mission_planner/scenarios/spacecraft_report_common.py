"""Общие сохранённые результаты космического сегмента spacecraft/svlbi.

Ресурсные поля относятся к SOAP-сегменту этих двух сценариев; новый прибор
подключает собственный экспорт. Общие MSB/domain/HTTP не знают этих полей.
Телеметрия, inference и samples не материализуются для отчёта.
"""

from functools import partial

from mission_planner.domain import Entity, EnsembleResult, PlanEvaluation
from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.physics.units import convert_value

SUMMARY = {
    'memory': {'minimum_free_bytes': ('minimum_memory_free_bytes', 'byte'),
               'terminal_bytes': ('terminal_memory_bytes', 'byte'), 'recorded_bytes': ('recorded_bytes', 'byte')},
    'battery': {'minimum_charge_ah': ('minimum_battery_charge_ah', 'A h'),
                'minimum_reserve_margin_ah': ('minimum_battery_reserve_margin_ah', 'A h')},
    'momentum': {'maximum_fraction': ('maximum_wheel_momentum_fraction', '1')},
    'thermal': {},
}
FINAL = {
    'memory': {'used_bytes_by_group': ('storage_used_bytes', 'byte', True)},
    'battery': {'final_charge_ah': ('battery_charge_ah', 'A h', False),
                'final_current_a': ('load_current_a', 'A', False), 'final_load_w': ('load_w', 'W', False)},
    'thermal': {'final_temperature_k': ('temperature_k', 'K', False)},
}


def _plain(value):
    """Копировать только выбранные малые поля, включая восстановленный EngineSpec."""
    if isinstance(value, Entity):
        return value.to_dict()
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def record_value(units, provenance, path, raw, source_unit, target_unit, source, *, vector=False, reason=None):
    """Сохранить величину с единицами и источником, включая явный пропуск."""
    if raw is None:
        value = None
    elif vector:
        if not isinstance(raw, list):
            raise PlannerError('REPORT_VALUE_INVALID', 'Нужен список измеренных компонент', field=path)
        value = [convert_value(item, source_unit, target_unit, field=path) for item in raw]
    else:
        value = convert_value(raw, source_unit, target_unit, field=path)
    units[path] = target_unit
    provenance[path] = {'source': source, 'source_unit': source_unit,
                        'status': 'recorded' if raw is not None else 'unavailable'}
    if raw is None:
        provenance[path]['reason'] = reason or 'В сохранённом результате нет этой величины'
    return value


def space_segment_report(evaluation, *, scenario_name, schema_version, objective_names=(),
                         resource_summary=None, resource_final=None,
                         ensemble=None, export_project_fingerprint=None):
    """Экспортировать выбранный PlanEvaluation; связанные результаты обязаны совпадать.

    Канонические objectives читаются только под своими именами. Другие цели
    сохраняются рядом, без неявного превращения NRMSE/Fisher в science_score.
    Счётчики каналов, если плагин их измеряет, называются downlink_a_bytes и
    downlink_b_bytes; downlinked_bytes означает уникальные переданные данные.
    """
    if not isinstance(evaluation, PlanEvaluation) or evaluation.schedule.scenario.scenario != scenario_name:
        raise PlannerError('REPORT_SCENARIO_MISMATCH', 'Нужен PlanEvaluation сценария ' + scenario_name)
    schedule, twin, science = evaluation.schedule, evaluation.twin, evaluation.science
    identity = schedule_hash(schedule)
    changes = evaluation.provenance.get('decision_changes')
    if changes is not None and (not isinstance(changes, dict) or changes.get('schema') != 'decision-changes-1.0'
                                or changes.get('schedule_hash') != identity):
        raise PlannerError('REPORT_SOURCE_MISMATCH', 'Изменения решений относятся к другой версии расписания')
    if twin is not None and schedule_hash(twin.schedule) != identity:
        raise PlannerError('REPORT_SOURCE_MISMATCH', 'L3 относится к другому расписанию')
    if science is not None and science.provenance.get('schedule_hash') not in (None, identity):
        raise PlannerError('REPORT_SOURCE_MISMATCH', 'L4 относится к другому расписанию')
    if ensemble is not None and (not isinstance(ensemble, EnsembleResult) or ensemble.schedule_hash != identity):
        raise PlannerError('REPORT_SOURCE_MISMATCH', 'Ансамбль относится к другому расписанию или типу')
    units, provenance = {}, {}

    record = partial(record_value, units, provenance)
    summary_fields = SUMMARY if resource_summary is None else resource_summary
    final_fields = FINAL if resource_final is None else resource_final

    objectives = {}
    for key in dict.fromkeys((*objective_names, *evaluation.objectives)):
        unit = evaluation.objective_units.get(key)
        objectives[key] = record('objectives.' + key, evaluation.objectives.get(key), unit, unit,
                                 'evaluation.objectives.' + key,
                                 reason='Цель с этим именем не определена или не измерена; другие метрики не подставляются')
    metrics = twin.metrics if twin else {}
    metric_units = twin.metric_units if twin else {}
    final = twin.final_state.get('resources', {}) if twin else {}
    telemetry_units = twin.telemetry_units if twin else {}
    resources = {group: {} for group in summary_fields}
    for group, fields in summary_fields.items():
        for name, (key, unit) in fields.items():
            resources[group][name] = record(f'resources.{group}.{name}', metrics.get(key), metric_units.get(key), unit,
                                             'twin.metrics.' + key)
    for group, fields in final_fields.items():
        for name, (key, unit, vector) in fields.items():
            resources[group][name] = record(f'resources.{group}.{name}', final.get(key), telemetry_units.get(key), unit,
                                             'twin.final_state.resources.' + key, vector=vector)
    resources['thermal']['model_status'] = final.get('thermal_status', 'not_recorded')
    margins = {}
    for key in sorted(metrics):
        if key.startswith('minimum_wheel_') and key.endswith('_margin_nms'):
            margins[key] = record('resources.momentum.minimum_margins_nms.' + key, metrics[key], metric_units.get(key), 'N m s',
                                  'twin.metrics.' + key)
    resources['momentum']['minimum_margins_nms'] = margins
    downlink = {name: record('downlink.' + name, metrics.get(key), metric_units.get(key), 'byte', 'twin.metrics.' + key,
                            reason='L3 не сохранил отдельный счётчик; длительность и номинальная скорость его не заменяют')
                for name, key in (('bytes_a', 'downlink_a_bytes'), ('bytes_b', 'downlink_b_bytes'), ('unique_bytes', 'downlinked_bytes'))}
    for name, key, unit in (('input_bytes', 'downlink_input_bytes', 'byte'), ('unique_fraction', 'downlinked_input_fraction', '1')):
        downlink[name] = record('downlink.' + name, metrics.get(key), metric_units.get(key), unit, 'twin.metrics.' + key,
                                reason='Нет полного L3, входного счётчика или положительного знаменателя')
    try:
        require_checked(schedule)
        confirmed, check_error = True, None
    except PlannerError as error:
        confirmed, check_error = False, error.code
    references = []
    owners = [('evaluation', evaluation), ('schedule', schedule), ('twin', twin),
              ('science', science), ('ensemble', ensemble), ('feedback', twin.feedback if twin else None)]
    for label, obj in owners:
        if obj is None:
            continue
        references.extend({'owner': label, 'field': key, 'artifact': ref.to_dict()} for key, ref in obj.payload_refs.items())
        references.extend({'owner': label, 'field': None, 'artifact': ref.to_dict()} for ref in getattr(obj, 'artifacts', []))
    robust = ensemble.summary if ensemble is not None else evaluation.robustness
    return {
        'schema_version': schema_version, 'scenario': schedule.scenario.to_dict(),
        'schedule': {'name': schedule.name, 'sha256': identity, 'status': schedule.status,
                     'epoch_utc': schedule.scenario.epoch_utc, 'horizon_s': schedule.scenario.horizon_s,
                     'actions': [action.to_dict() for action in schedule.actions],
                     'blocks': [{'name': block.name, 'start_s': block.start_s, 'node_name': block.node.name,
                                 'level': block.node.level, 'mode': block.node.mode,
                                 'action_map': dict(block.action_map)} for block in schedule.blocks],
                     'repaired_decisions': _plain(schedule.repaired_decisions)},
        'objectives': objectives, 'objective_uncertainty': _plain(evaluation.objective_uncertainty),
        'resources': resources, 'downlink': downlink,
        'execution': {'final_state': _plain(twin.final_state) if twin else None,
                      'telemetry_units': dict(telemetry_units)},
        'science_summary': {'metrics': _plain(science.metrics) if science else {},
                            'metric_units': dict(science.metric_units) if science else {}},
        'robustness': {'status': 'recorded' if robust else 'not_run',
                       'source_ref': ensemble.name if ensemble else evaluation.name,
                       'summary': _plain(robust)},
        'bottlenecks': [], 'bottlenecks_status': 'not_computed',
        'bottlenecks_reason': 'Полный criticality ranking ещё не реализован; минимальные запасы не заменяют его',
        'feasibility': {'ok': bool(evaluation.feasible and confirmed and twin is not None and twin.success),
                        'evaluation_feasible': evaluation.feasible, 'schedule_confirmation_current': confirmed,
                        'schedule_confirmation_error': check_error, 'check_level': schedule.diagnostics.get('check_level'),
                        'l3_success': twin.success if twin else None,
                        'violations': [v.to_dict() for v in schedule.violations],
                        'l3_violations': [v.to_dict() for v in twin.feedback.violations] if twin else []},
        'run_metadata': {'evaluation_ref': evaluation.name, 'schedule_hash': identity,
                          'twin_ref': twin.name if twin else None, 'science_ref': science.name if science else None,
                          'ensemble_ref': ensemble.name if ensemble else None,
                          'export_project_fingerprint': export_project_fingerprint,
                          'seed': schedule.scenario.seed, 'sandbox': schedule.scenario.sandbox,
                          'l3_fidelity': twin.fidelity if twin else None, 'l4_fidelity': science.fidelity if science else None,
                          'l3_applicability': list(twin.applicability) if twin else [],
                          'l4_applicability': list(science.applicability) if science else [],
                          'l4_schedule_identity': ('confirmed' if science and science.provenance.get('schedule_hash') == identity
                                                   else 'not_recorded'),
                          'recorded_engines': {label: _plain(obj.provenance.get('engine')) for label, obj in
                                               (('twin', twin), ('science', science)) if obj is not None},
                          'evaluation_provenance': {key: _plain(evaluation.provenance[key]) for key in
                              ('versions', 'feasibility_reason', 'decision_changes') if key in evaluation.provenance}},
        'metric_units': units, 'metric_provenance': provenance, 'artifact_refs': references,
    }
