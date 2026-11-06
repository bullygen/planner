"""Общий L2–L4 → L1: независимые случаи восстановления выбранным адаптером.

Здесь нет видов приборов, отказов, ресурсов или научного score. Twin поставляет
recovery_model с validate_event/prepare; scheduler чинит обычный ScheduleCandidate.
В памяти между случаями остаются скаляры и различия решений, без L3/L4 массивов.
"""

import math
from copy import deepcopy
from time import perf_counter

from mission_planner.domain import DynamicConstraintFeedback
from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.science import degradation
from mission_planner.storage.local_project_store import digest
from mission_planner.plugins.twin.rollouts import rollout_scope


def selected_model(scenario, registry):
    """Контракт доверенного установленного плагина; JSON не импортирует код."""
    factory = getattr(registry.resolve('twin', scenario), 'recovery_model', None)
    model = factory() if callable(factory) else None
    if not all(callable(getattr(model, name, None)) for name in ('validate_event', 'prepare')):
        raise PlannerError('RECOVERY_MODEL_NOT_AVAILABLE', 'Twin должен предоставлять recovery_model с validate_event и prepare')
    return model


def validate_case(scenario, registry, case, *, schedule=None):
    """Общие границы поиска; смысл event проверяет только адаптер прибора."""
    if (not isinstance(case, dict) or set(case) != {'event', 'window_s', 'goal_ids'}
            or not isinstance(case['event'], dict)):
        raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'Случай требует event, window_s и goal_ids')
    window, ids = case['window_s'], case['goal_ids']
    if (not isinstance(window, (list, tuple)) or len(window) != 2
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in window)
            or not scenario.config.get('past_until_s', 0.) <= window[0] < window[1] <= scenario.horizon_s
            or any(abs(v/scenario.time_quantum_s-round(v/scenario.time_quantum_s)) > 1e-8 for v in window)
            or not isinstance(ids, list) or not ids or any(not isinstance(k, str) or not k for k in ids)
            or len(ids) != len(set(ids))):
        raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'Нужны будущее окно на сетке и уникальные goal_ids')
    if schedule is not None and set(ids) - {g.name for g in schedule.goals.get_items()}:
        raise PlannerError('GOAL_UNKNOWN', 'Случай recovery ссылается на неизвестную цель')
    scheduler = registry.resolve('scheduler', scenario)
    if not all(scheduler.spec.capabilities.get(k) for k in ('physical_checks', 'local_window', 'block_configuration_revalidation')):
        raise PlannerError('ENGINE_CAPABILITY_MISSING', 'Recovery требует локального физического repair с перепроверкой блоков')
    model = selected_model(scenario, registry)
    model.validate_event(scenario, registry, case['event'], window_s=window, schedule=schedule)
    return model


def validate_configuration(scenario, registry, configuration):
    """Конечная взвешенная совокупность, не Monte Carlo и не доверительный интервал."""
    if (not isinstance(configuration, dict) or configuration.get('mode') != 'recovery'
            or set(configuration) - {'mode', 'cases', 'seed', 'science_degradation', 'cvar_alpha', 'quantiles'}
            or type(configuration.get('seed')) is not int or configuration['seed'] < 0):
        raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'Нужны mode=recovery, cases и неотрицательный seed')
    cases, names = configuration.get('cases'), set()
    if not isinstance(cases, list) or not cases:
        raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'Задайте непустой список cases')
    for case in cases:
        if (not isinstance(case, dict) or set(case) != {'name', 'probability', 'event', 'window_s', 'goal_ids'}
                or not isinstance(case['name'], str) or not case['name'] or case['name'] in names
                or type(case['probability']) not in (int, float) or not math.isfinite(case['probability'])
                or not 0 <= case['probability'] <= 1):
            raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'Нужны уникальные имена cases и probability в [0,1]')
        names.add(case['name'])
        validate_case(scenario, registry, {k: case[k] for k in ('event', 'window_s', 'goal_ids')})
    if not math.isclose(math.fsum(c['probability'] for c in cases), 1., abs_tol=1e-12, rel_tol=0):
        raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'Вероятности cases должны давать 1')
    alpha, quantiles = configuration.get('cvar_alpha', .95), configuration.get('quantiles', [.05, .5, .95])
    if (type(alpha) not in (int, float) or not 0 <= alpha < 1 or not isinstance(quantiles, list)
            or any(type(q) not in (int, float) or not 0 <= q <= 1 for q in quantiles)):
        raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'Нужны cvar_alpha в [0,1) и quantiles в [0,1]')
    degradation.validate_comparisons(configuration)


def repair_case(schedule, registry, case):
    """Одна сохраняемая версия плана; та же процедура используется оценкой L1."""
    require_checked(schedule)
    if schedule.diagnostics.get('check_level') != 'dynamics':
        raise PlannerError('PLAN_RECHECK_REQUIRED', 'Перед recovery нужна физическая проверка исходного плана')
    model = validate_case(schedule.scenario, registry, case, schedule=schedule)
    draft, receipt = model.prepare(schedule, case['event'], window_s=case['window_s'], goal_ids=case['goal_ids'])
    provider = getattr(model, 'repair_feedback', None)
    feedback = provider(draft) if callable(provider) else DynamicConstraintFeedback(name='recovery')
    if not isinstance(feedback, DynamicConstraintFeedback):
        raise PlannerError('RECOVERY_MODEL_INVALID', 'repair_feedback должен вернуть DynamicConstraintFeedback')
    from mission_planner.app.scheduling import run_scheduler, selected_scheduler
    result = run_scheduler(selected_scheduler(registry, draft.scenario), 'repair', draft,
        feedback.clone(), window_s=case['window_s'], goal_ids=case['goal_ids'],
        revalidate_block_configuration=True)
    result.diagnostics['recovery'] = deepcopy(receipt) | {
        'outcome': 'confirmed' if result.status == 'FEASIBLE' else 'unconfirmed'}
    result.parent_ref = schedule.name
    if result.status == 'FEASIBLE':
        require_checked(result)
        if result.diagnostics.get('check_level') != 'dynamics':
            raise PlannerError('PLAN_RECHECK_REQUIRED', 'Recovery требует физически проверенного результата scheduler')
    return result


def decision_changes(before, after):
    """Скаляр repair_distance не определён: показать каждое изменённое решение."""
    old, new = {a.name: a for a in before.actions}, {a.name: a for a in after.actions}
    changes = []
    for key in sorted(old.keys() | new.keys()):
        left = old[key].to_dict() if key in old else {}
        right = new[key].to_dict() if key in new else {}
        fields = {field: {'before': left.get(field), 'after': right.get(field)}
                  for field in sorted(left.keys() | right.keys()) if left.get(field) != right.get(field)}
        if fields:
            changes.append({'action_id': key, 'fields': fields})
    return changes


def _observe(schedule, registry, seed, specs, control, *, rollout_recorder=None, context=None, evidence=None):
    if control:
        control()
    with rollout_scope(rollout_recorder, schedule, seed, context or {},
                       evidence=evidence if evidence is not None else {}) as run:
        execution = run.call(registry.resolve('twin', schedule.scenario), 'simulate_nominal', schedule, seed=seed)
        if not execution.success:
            raise PlannerError('RECOVERY_EXECUTION_UNCONFIRMED', 'L3 не подтвердил исполнение',
                               violations=[v.code for v in execution.feedback.violations])
        if control:
            control()
        data = run.call(registry.resolve('observation', schedule.scenario), 'generate', execution, seed=seed)
        if control:
            control()
        engine = registry.resolve('science', schedule.scenario)
        options = {'retain_curve': False} if engine.spec.capabilities.get('compact_ensemble_inference') else {}
        science = run.call(engine, 'infer', data, **options)
        return degradation.metric_snapshot(science.to_dict(), specs)


def assess_recovery(schedule, registry, configuration, *, control=None, progress=None, rollout_recorder=None):
    """Полный replay каждого случая; общие seeds пары, без фиктивного checkpoint."""
    validate_configuration(schedule.scenario, registry, configuration)
    require_checked(schedule)
    if schedule.diagnostics.get('check_level') != 'dynamics':
        raise PlannerError('PLAN_RECHECK_REQUIRED', 'Перед recovery нужна физическая проверка')
    cases = configuration['cases']
    for case in cases:
        validate_case(schedule.scenario, registry, {k: case[k] for k in ('event', 'window_s', 'goal_ids')}, schedule=schedule)
    specs, seed = configuration.get('science_degradation', []), configuration['seed']
    nominal_evidence = {}
    nominal = _observe(schedule, registry, seed, specs, control, rollout_recorder=rollout_recorder,
                       context={'phase': 'recovery_nominal', 'changes': []}, evidence=nominal_evidence)
    rows, mass = [], math.fsum(c['probability'] for c in cases)
    for case in cases:
        if control:
            control()
        started, repaired = perf_counter(), None
        row = {'case': case['name'], 'weight': case['probability']/mass, 'repair_success': False,
               'science_degradation': degradation.compare(nominal, {}, specs), 'decision_changes': None}
        phase = 'repair'
        try:
            repaired = repair_case(schedule, registry, {k: case[k] for k in ('event', 'window_s', 'goal_ids')})
            row.update(replanning_wall_s=perf_counter()-started, repair_status=repaired.status,
                       violations=[v.code for v in repaired.violations], candidate_schedule_hash=schedule_hash(repaired),
                       decision_changes=decision_changes(schedule, repaired))
            if repaired.status == 'FEASIBLE':
                phase = 'science'
                actual = _observe(repaired, registry, seed, specs, control, rollout_recorder=rollout_recorder,
                    context={'phase': 'recovery', 'case': case, 'changes': []}, evidence=row)
                row.update(repair_success=True, science_degradation=degradation.compare(nominal, actual, specs))
        except PlannerError as error:
            # Ошибки контракта, единиц, отмена и бюджеты не становятся физическими отказами.
            if error.code != 'RECOVERY_EXECUTION_UNCONFIRMED' and not (
                    phase == 'repair' and error.code in {'LOCKED_PLAN', 'WINDOW_FEEDBACK_OUTSIDE'}):
                raise
            row.update(error={'code': error.code, 'message': error.message, 'details': error.details}, error_phase=phase)
        finally:
            row.setdefault('replanning_wall_s', perf_counter()-started)
            repaired = None
        rows.append(row)
        if progress:
            progress({'completed': len(rows), 'total': len(cases), 'case': case['name']})
    details, metrics, units = degradation.summarize(rows, specs, alpha=configuration.get('cvar_alpha', .95),
                                                  probabilities=configuration.get('quantiles', [.05, .5, .95]))
    from mission_planner.plugins.twin.failure_comparison import group as comparison_group, report as comparison_report
    comparison = comparison_report(schedule_hash(schedule), 'finite_weighted_event_scenarios', specs,
        [comparison_group(row['case'], row['weight'], [row], specs, success_field='repair_success') for row in rows])
    return {'schema': 'recovery-1.0', 'estimator': 'finite_weighted_event_scenarios', 'samples': rows,
        'failure_comparison': comparison,
        'nominal': nominal, 'science_degradation': details, **metrics,
        **({'nominal_rollout_ref': nominal_evidence['rollout_ref']} if nominal_evidence else {}),
        'confirmed_repair_probability': math.fsum(r['weight'] for r in rows if r['repair_success']),
        'case_count': len(rows), 'repair_distance': None, 'schedule_hash': schedule_hash(schedule),
        'configuration_hash': digest(configuration), 'metric_units': units | {'confirmed_repair_probability': '1', 'case_count': '1'},
        'applicability': ['Вероятности относятся к заданным cases и бюджету поиска, без MC confidence interval',
                          'Неподтверждённый поиск не доказывает невозможность восстановления',
                          'Научные потери включают неизбежную потерю данных прошлого; полного сохранения науки repair не обещает']}
