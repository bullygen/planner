"""Antennaarray §§24–25: экспорт сохранённых L1–L4 результатов без вычисления науки.

Не используется spacecraft/svlbi/training. Читает только малые метрики и
ссылки: telemetry, covariance, inference и MC samples не материализуются.
Неизмеренные величины остаются null с причиной в metric_provenance.
"""

from mission_planner.domain import Entity, EnsembleResult, PlanEvaluation, SyntheticDataset
from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.physics.units import convert_value


SPEED = {
    'scans_total': ('scans_total', '1'),
    'scans_successful': ('successful_scans', '1'),
    'baseline_observations_total': ('successful_baseline_delays', '1'),
    'observations_target_fraction': ('observations_target_fraction', '1'),
    'mean_scan_duration_s': ('mean_scan_duration_s', 's'),
    'mean_slew_duration_s': ('mean_slew_time_s', 's'),
    'median_switch_interval_s': ('median_source_switch_interval_s', 's'),
    'p90_switch_interval_s': ('p90_source_switch_interval_s', 's'),
    'idle_fraction': ('idle_fraction', '1'),
    'science_duty_cycle': ('science_duty_cycle', '1'),
    'mean_stations_per_scan': ('mean_stations_per_scan', '1'),
    'minimum_stations_in_successful_scan': ('minimum_stations_in_successful_scan', '1'),
}
SCIENCE = {
    'sky_coverage_score': ('celestial_occupied_pixel_fraction', '1'),
    'fisher_logdet_eop': ('fisher_logdet_scaled', '1'),
    'fisher_condition_number': ('fisher_condition_number', '1'),
    'formal_sigma_xp': ('sigma_xp_rad', 'rad'),
    'formal_sigma_yp': ('sigma_yp_rad', 'rad'),
    'formal_sigma_ut1': ('sigma_ut1_s', 's'),
}
ROBUSTNESS = {
    'robustness_mean': ('mean_science_retention', '1'),
    'robustness_p05': ('p05_science_retention', '1'),
    'robustness_worst_case': ('worst_case_science_retention', '1'),
}
RUNTIME = {'planning_wall_time_s': 's', 'l3_simulator_calls': '1', 'l4_synthetic_runs': '1'}
EOP_SIGMA = {'sigma_xp_rad', 'sigma_yp_rad', 'sigma_ut1_s'}


def _plain(value):
    """JSON-копия малых полей, включая восстановленный MSB EngineSpec provenance."""
    if isinstance(value, Entity):
        return value.to_dict()
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _selection(value, expected, identity, label):
    """Исключить чужую версию плана до объединения результатов."""
    if value is not None and (not isinstance(value, expected) or value.schedule_hash != identity):
        raise PlannerError('REPORT_SOURCE_MISMATCH', 'Источник отчёта относится к другому расписанию или типу', source=label)
    return value


def _summary(value):
    """Только компактная статистика ошибок; ECDF остаётся отдельным артефактом."""
    fields = ('names', 'bias', 'std', 'rmse', 'coverage', 'nominal_interval_confidence',
              'conditioning', 'identifiable_probability_mass', 'sample_count', 'std_definition')
    return {key: _plain(value[key]) for key in fields if key in value}


def _sessions(schedule):
    """Сохранённые session-узлы и отдельная группа действий вне таких узлов.

Вложенность берётся из PlanNode/action_map, а не угадывается по имени цели.
Действие экспортируется ровно один раз; исходные blocks сохраняются отдельно.
"""
    actions = {action.name: action for action in schedule.actions}
    if len(actions) != len(schedule.actions):
        raise PlannerError('REPORT_SCHEDULE_INVALID', 'Повторное имя действия')
    assigned, sessions = set(), []

    def append(identifier, names, scope, path):
        if len(names) != len(set(names)) or not set(names) <= actions.keys() or assigned.intersection(names):
            raise PlannerError('REPORT_SCHEDULE_INVALID', 'Неоднозначная принадлежность действия сеансу')
        members = sorted((actions[name] for name in names), key=lambda action: (action.start_s, action.name))
        sessions.append({'id': identifier, 'scope': scope, 'node_path': path,
                         'start_s': min((a.start_s for a in members), default=None),
                         'end_s': max((a.get_end_s() for a in members), default=None),
                         'actions': [a.to_dict() for a in members]})
        assigned.update(names)

    def visit(node, placement, path, ancestors):
        if len(path) > 6 or id(node) in ancestors:
            raise PlannerError('REPORT_SCHEDULE_INVALID', 'Некорректная иерархия сеансов')
        if node.level == 'session':
            from mission_planner.domain.hierarchy import flatten_node
            names = []
            for action in flatten_node(node):
                key = '/'.join((*path, action.name))
                if key not in placement.action_map:
                    raise PlannerError('REPORT_SCHEDULE_INVALID', 'Сеанс не имеет полного action_map')
                names.append(placement.action_map[key])
            append(placement.name + '/' + '/'.join(path or [node.name]), names, 'declared_session', [placement.name, *path])
        else:
            for child in node.children:
                visit(child, placement, [*path, child.name], ancestors | {id(node)})

    for placement in schedule.blocks:
        visit(placement.node, placement, [], set())
    remainder = [name for name in actions if name not in assigned]
    if remainder or not sessions:
        append(schedule.name, remainder, 'actions_without_session_node', [])
    return sessions


def antenna_plan_report(evaluation, *, ensemble=None, recovery=None, dataset=None,
                        measurement=None, measurement_source=None, export_project_fingerprint=None):
    """Вернуть JSON-контракт antennaarray-plan-result-1.0 из известных результатов.

ensemble — сохранённый MC, recovery — отдельный конечный набор событий,
dataset — необязательная ссылка на исходные синтетические данные. Все должны
иметь тот же schedule_hash. Экспорт не запускает L2, L3, L4 или Monte Carlo.
"""
    if not isinstance(evaluation, PlanEvaluation) or evaluation.schedule.scenario.scenario != 'antennaarray':
        raise PlannerError('REPORT_SCENARIO_MISMATCH', 'Нужен PlanEvaluation сценария antennaarray')
    schedule, science, twin = evaluation.schedule, evaluation.science, evaluation.twin
    scenario = schedule.scenario
    identity = schedule_hash(schedule)
    changes = evaluation.provenance.get('decision_changes')
    if changes is not None and (changes.get('schema') != 'decision-changes-1.0' or changes.get('schedule_hash') != identity):
        raise PlannerError('REPORT_SOURCE_MISMATCH', 'Изменения решений относятся к другой версии расписания')
    ensemble = _selection(ensemble, EnsembleResult, identity, 'ensemble')
    recovery = _selection(recovery, EnsembleResult, identity, 'recovery')
    dataset = _selection(dataset, SyntheticDataset, identity, 'dataset')
    if twin is not None and schedule_hash(twin.schedule) != identity:
        raise PlannerError('REPORT_SOURCE_MISMATCH', 'L3 относится к другому расписанию')
    if measurement is not None:
        from mission_planner.app.evaluation_measurements import SCHEMA
        if (not isinstance(measurement, dict) or measurement.get('schema') != SCHEMA
                or measurement.get('evaluation_ref') != evaluation.name
                or measurement.get('schedule_hash') != identity or measurement.get('request_completed') is not True
                or measurement.get('scope') != 'one_evaluate_request_including_repair_and_nested_assessment'
                or type(measurement.get('random_seed')) is not int
                or not isinstance(measurement.get('id'), str) or not measurement['id']
                or measurement.get('planning_wall_time_s') is None):
            raise PlannerError('REPORT_SOURCE_MISMATCH', 'Измерение относится к другому результату или scope')
    embedded = evaluation.robustness
    mc = ensemble.summary if ensemble else embedded if embedded.get('estimator') == 'stratified_monte_carlo' else {}
    events = recovery.summary if recovery else embedded if embedded.get('schema') == 'antenna-recovery-1.0' else {}
    if ensemble and mc.get('estimator') != 'stratified_monte_carlo':
        raise PlannerError('REPORT_SOURCE_MISMATCH', 'Для ensemble нужен сохранённый Monte Carlo')
    if recovery and events.get('schema') != 'antenna-recovery-1.0':
        raise PlannerError('REPORT_SOURCE_MISMATCH', 'Для recovery нужен результат antenna_recovery')
    sources = {'evaluation': evaluation.name, 'science': science.name if science else None,
               'twin': twin.name if twin else None, 'ensemble': ensemble.name if ensemble else None,
               'recovery': recovery.name if recovery else None, 'dataset': dataset.name if dataset else None,
               'embedded_ensemble': bool(mc and ensemble is None),
               'embedded_recovery': bool(events and recovery is None)}
    units, provenance = {}, {}

    def record(group, name, value, unit, source, reason=None):
        units.setdefault(group, {})[name] = unit
        provenance[f'{group}.{name}'] = {'source': source, 'status': 'available' if value is not None else 'unavailable'}
        if value is None:
            provenance[f'{group}.{name}']['reason'] = reason or 'Метрика отсутствует в сохранённом результате'
        return value

    def mapped(group, mapping, values, source_units, prefix):
        result = {}
        for name, (key, unit) in mapping.items():
            raw = values.get(key)
            value = None if raw is None else convert_value(raw, source_units.get(key), unit, field=key)
            result[name] = record(group, name, value, unit, prefix + '.' + key)
            provenance[f'{group}.{name}']['source_unit'] = source_units.get(key)
        return result

    metrics = science.metrics if science else {}
    metric_units = science.metric_units if science else {}
    speed = mapped('speed_metrics', SPEED, metrics, metric_units, 'science.metrics')
    scientific = mapped('science_metrics', SCIENCE, metrics, metric_units, 'science.metrics')
    robust = mapped('robustness_metrics', ROBUSTNESS, events, events.get('metric_units', {}), 'recovery.summary')
    stats = _summary(mc.get('inference', {}))
    names = stats.get('names', [])
    if not isinstance(names, list) or any(not isinstance(name, str) for name in names) or len(names) != len(set(names)):
        raise PlannerError('REPORT_STATISTICS_INVALID', 'Некорректная система параметров MC')
    for statistic in ('rmse', 'bias'):
        values = stats.get(statistic, [])
        if not isinstance(values, list) or len(values) != len(names):
            raise PlannerError('REPORT_STATISTICS_INVALID', 'Несогласованные имена и статистика MC')
        for parameter, unit in [('xp', 'rad'), ('yp', 'rad'), ('ut1', 's')]:
            canonical = parameter + '_' + unit
            raw = values[names.index(canonical)] if canonical in names else None
            value = None if raw is None else convert_value(raw, unit, unit, field=canonical)
            if statistic == 'rmse' and value is not None and value < 0:
                raise PlannerError('REPORT_STATISTICS_INVALID', 'Отрицательный RMSE')
            key = 'mc_' + statistic + '_' + parameter
            scientific[key] = record('science_metrics', key, value, unit, 'ensemble.summary.inference.' + statistic)
    # P(исполнение и явные три порога sigma), а не физическая success_probability
    # без научных условий и не условная вероятность по удачным реализациям.
    embedded_config = scenario.config.get('robustness', {}).get('configuration', {})
    probability, probability_source = None, None
    probability_reason = 'Нет ансамбля с полным набором трёх порогов sigma ПВЗ'
    for summary, config, prefix in [(mc, ensemble.configuration if ensemble else embedded_config, 'ensemble'),
                                     (events, recovery.configuration if recovery else embedded_config, 'recovery')]:
        requirements = config.get('science_requirements', [])
        valid = (len(requirements) == 3 and {r.get('metric') for r in requirements} == EOP_SIGMA
                 and all(r.get('relation') == 'max' for r in requirements))
        if not summary or not valid:
            continue
        if prefix == 'recovery' and summary.get('quality_unknown_probability_mass') != 0:
            probability_reason = 'Часть вероятностной массы имеет неизвестное достижение порогов'
            continue
        key = 'success_probability' if prefix == 'ensemble' else 'quality_pass_probability_confirmed'
        raw = summary.get(key)
        if raw is not None:
            probability = convert_value(raw, summary.get('metric_units', {}).get(key), '1', field=key)
            if not 0 <= probability <= 1:
                raise PlannerError('REPORT_STATISTICS_INVALID', 'Вероятность вне [0,1]')
            probability_source = prefix + '.summary.' + key
            break
    robust['eop_quality_pass_probability'] = record('robustness_metrics', 'eop_quality_pass_probability',
        probability, '1', probability_source, probability_reason)
    runtime = {}
    for key, unit in RUNTIME.items():
        raw = measurement.get(key) if measurement else None
        if raw is not None:
            value = convert_value(raw, measurement.get('metric_units', {}).get(key), unit, field=key)
            if value < 0 or (key != 'planning_wall_time_s' and
                            (type(raw) is not int or measurement.get('counter_support', {}).get(key) is not True)):
                raise PlannerError('REPORT_MEASUREMENT_INVALID', 'Нужно неотрицательное измерение; счётчик должен поддерживаться плагином')
            value = int(value) if key != 'planning_wall_time_s' else value
        else:
            value = None
        reason = ('Плагин не объявил измеряемую границу полного метода' if measurement and key != 'planning_wall_time_s'
                  else 'Для выбранного результата не выбрано сохранённое измерение вычислительного scope')
        runtime[key] = record('run_metadata', key, value, unit,
                             'measurement.' + key if measurement else None, reason)
    violations = [v.to_dict() for v in schedule.violations]
    if twin:
        violations.extend(v.to_dict() for v in twin.feedback.violations)
    confirmation_error = None
    try:
        require_checked(schedule)
        current = True
    except PlannerError as error:
        current = False
        confirmation_error = {'code': error.code, 'message': error.message}
    feasible = evaluation.feasible and current and twin is not None and twin.success
    reasons = []
    if not current:
        reasons.append('SCHEDULE_NOT_CURRENTLY_CONFIRMED')
    if twin is None or not twin.success:
        reasons.append('PHYSICAL_EXECUTION_NOT_CONFIRMED')
    if not evaluation.feasible:
        reasons.append(evaluation.provenance.get('feasibility_reason', 'EVALUATION_INFEASIBLE'))
    refs = []
    for label, obj in [('schedule', schedule), ('twin', twin), ('science', science),
                       ('ensemble', ensemble), ('recovery', recovery), ('dataset', dataset)]:
        if obj is None:
            continue
        for field, ref in obj.payload_refs.items():
            refs.append({'owner': label, 'field': field, 'artifact': ref.to_dict()})
        for ref in getattr(obj, 'artifacts', []):
            refs.append({'owner': label, 'field': None, 'artifact': ref.to_dict()})
    measurement_source = measurement_source or {}
    if measurement_source.get('artifact'):
        refs.append({'owner': 'measurement', 'field': 'evaluation_measurements',
                     'artifact': _plain(measurement_source['artifact'])})
    # source provenance сохраняется; текущая установленная версия не выдаётся
    # за реализацию, создавшую архивный результат.
    return {
        'schema_version': 'antennaarray-plan-result-1.0', 'scenario_snapshot': scenario.to_dict(),
        'decision_vector': _plain(schedule.repaired_decisions),
        'decision_changes': _plain(evaluation.provenance.get('decision_changes')),
        'decision_changes_status': 'saved' if evaluation.provenance.get('decision_changes') else 'not_recorded',
        'schedule': {'name': schedule.name, 'sha256': identity, 'epoch_utc': scenario.epoch_utc,
                     'horizon_s': scenario.horizon_s, 'sessions': _sessions(schedule),
                     'blocks': [b.to_dict() for b in schedule.blocks]},
        'feasibility': {'ok': feasible, 'evaluation_feasible': evaluation.feasible,
                        'schedule_status': schedule.status, 'current_checked_hash': schedule.checked_hash == identity,
                        'confirmation_current': current, 'confirmation_error': confirmation_error,
                        'check_level': schedule.diagnostics.get('check_level'),
                        'violations': violations, 'reasons': reasons, 'repair_distance': None,
                        'repair_distance_status': 'not_defined',
                        'repair_distance_reason': 'По решению пользователя скаляр не определяется; изменения решений показываются отдельно'},
        'speed_metrics': speed, 'science_metrics': scientific, 'robustness_metrics': robust,
        'simulator_summary': {'status': 'saved' if twin else 'not_run',
                              'success': twin.success if twin else None,
                              'final_state': _plain(twin.final_state) if twin else None,
                              'fidelity': twin.fidelity if twin else None,
                              'provenance': _plain(twin.provenance) if twin else {},
                              'applicability': list(twin.applicability) if twin else []},
        'synthetic_data_summary': {'dataset_ref': sources['dataset'],
                                   'baseline_observations_total': speed['baseline_observations_total'],
                                   'fidelity': science.fidelity if science else None,
                                   'science_provenance': _plain(science.provenance) if science else {},
                                   'dataset_provenance': _plain(dataset.provenance) if dataset else {},
                                   'applicability': list(science.applicability) if science else []},
        'run_metadata': {'optimizer_engine': scenario.profile.outer, 'scheduler_engine': scenario.profile.scheduler,
                         'dynamics_simulator': scenario.profile.twin, 'science_engine': scenario.profile.science,
                         'observation_engine': scenario.profile.observation, 'engine_ids_scope': 'saved_scenario_profile',
                         'random_seed': measurement['random_seed'] if measurement else scenario.seed,
                         'random_seed_scope': 'evaluate_intent; ensemble seeds stored separately' if measurement else 'scenario_default; see saved stage provenance',
                         'project_revision': measurement_source.get('source_sha256'),
                         'project_revision_kind': 'source_sha256' if measurement_source.get('source_sha256') else None,
                         'export_project_fingerprint': export_project_fingerprint,
                         'measurement': _plain(measurement), 'measurement_source': _plain(measurement_source),
                         'sources': sources, **runtime},
        'metric_units': units, 'metric_provenance': provenance, 'artifact_refs': refs,
        'metric_definitions': {
            'sky_coverage_score': 'celestial_occupied_pixel_fraction: доля посещённых HEALPix ячеек полной сферы ICRF',
            'sky_coverage_configuration': _plain(scenario.config.get('science', {}).get('sky_coverage')),
            'fisher_logdet_eop': 'ln det эффективной информации ПВЗ в заданных безразмерных scales; nuisance исключены',
            'fisher_parameter_scales': _plain(scenario.config.get('science', {}).get('parameter_scales', [])[:3]),
            'mean_slew_duration_s': 'Среднее максимальных длительностей станций каждого физически выполненного скана',
            'switch_interval_s': 'Start-to-start последовательных смен источника среди успешных сканов',
            'mean_scan_duration_s': 'Среднее длительностей успешных сканов с пригодными задержками',
            'observations_target_fraction': {'unit': scenario.config.get('observation_unit'),
                                            'target_per_day': scenario.config.get('target_observations_per_day')},
            'robustness': 'R=det(F_after)/det(F_nominal) по сохранённым альтернативным recovery cases',
            'idle_fraction': 'Доля горизонта вне подтверждённых интервалов занятости; после отказа неизвестное будущее не доказано свободным',
        },
        'ensemble_summary': {'estimator': mc.get('estimator'), 'n_runs': mc.get('n_runs'),
                             'sampling_protocol': _plain(mc.get('sampling_protocol')), 'eop_errors': stats,
                             'success_interval': _plain(mc.get('success_interval')),
                             'requirements': _plain(ensemble.configuration.get('science_requirements', []) if ensemble else embedded_config.get('science_requirements', []))},
        'recovery_summary': {key: _plain(events.get(key)) for key in
            ('estimator', 'case_count', 'science_retention_known_probability_mass', 'quality_unknown_probability_mass',
             'quality_pass_probability_confirmed', 'quality_status', 'policy', 'applicability')},
    }
