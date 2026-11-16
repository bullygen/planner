"""L2–L4 → L1, только antennaarray: фактическое восстановление по заданным событиям.

Каждый случай независимо начинается от исходного подтверждённого плана.
Используются существующие события, управляемая остановка, native repair и L4.
Вероятности задаёт пользователь; конечный взвешенный набор не выдаётся за MC.
Между случаями сохраняются лишь скаляры, hashes и диагностика, без L4 матриц.
"""

import math
from copy import deepcopy
from time import perf_counter

from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.physics.units import physical_unit
from mission_planner.plugins.scheduler.antenna.antenna_events import validate_antenna_event
from mission_planner.plugins.scheduler.antenna.antenna_events import prepare_antenna_event
from mission_planner.plugins.scheduler.antenna.antenna_events import repair_antenna_event
from mission_planner.storage.local_project_store import digest
from mission_planner.plugins.twin.rollouts import rollout_scope
from mission_planner.plugins.twin.antenna.antenna_recovery_metrics import changed_goal_count
from mission_planner.plugins.twin.antenna.antenna_recovery_metrics import science_comparison
from mission_planner.plugins.twin.antenna.antenna_recovery_metrics import science_summary

MODE = 'antenna_recovery'


def validate_configuration(scenario, registry, configuration):
    """Отклонить неизвестные поля, неверные события/веса/единицы до nominal run."""
    if scenario.scenario != 'antennaarray':
        raise PlannerError('ENGINE_SCENARIO_MISMATCH', 'antenna_recovery предназначен только для наземной антенной сети')
    if (not isinstance(configuration, dict) or configuration.get('mode') != MODE
            or set(configuration) - {'mode', 'cases', 'seed', 'science_requirements'}):
        raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'Нужны mode=antenna_recovery, cases, seed и необязательные science_requirements')
    if type(configuration.get('seed')) is not int or configuration['seed'] < 0:
        raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'seed должен быть неотрицательным целым')
    cases, names = configuration.get('cases'), set()
    if not isinstance(cases, list) or not cases:
        raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'Задайте непустой набор альтернативных событий cases')
    for case in cases:
        if (not isinstance(case, dict) or set(case) - {'name', 'probability', 'event', 'window_s', 'goal_ids', 'release_future_locks'}
                or not isinstance(case.get('name'), str) or not case['name'] or case['name'] in names):
            raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'Нужны уникальные имена случаев и известные поля')
        names.add(case['name'])
        probability = case.get('probability')
        if type(probability) not in (int, float) or not math.isfinite(probability) or not 0 <= probability <= 1:
            raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'Каждый случай требует probability в [0,1]')
        at_s, _ = validate_antenna_event(scenario, case.get('event'))
        if type(case.get('release_future_locks', False)) is not bool:
            raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'release_future_locks должно быть bool')
        if 'goal_ids' in case and (not isinstance(case['goal_ids'], list) or any(not isinstance(k, str) for k in case['goal_ids'])
                                   or len(set(case['goal_ids'])) != len(case['goal_ids'])):
            raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'goal_ids — список уникальных ID целей')
        if 'window_s' in case:
            window = case['window_s']
            if (not isinstance(window, (list, tuple)) or len(window) != 2
                    or any(type(v) not in (int, float) or not math.isfinite(v) for v in window)
                    or not at_s <= window[0] < window[1] <= scenario.horizon_s
                    or any(abs(v/scenario.time_quantum_s-round(v/scenario.time_quantum_s)) > 1e-8 for v in window)):
                raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'window_s должно лежать после события, внутри горизонта и на сетке')
    if not math.isclose(math.fsum(case['probability'] for case in cases), 1., abs_tol=1e-12, rel_tol=0):
        raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'Вероятности альтернативных случаев должны давать 1')
    requirements = configuration.get('science_requirements', [])
    if not isinstance(requirements, list):
        raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'science_requirements должен быть списком')
    for requirement in requirements:
        if (not isinstance(requirement, dict) or set(requirement) != {'metric', 'relation', 'threshold', 'unit'}
                or not isinstance(requirement['metric'], str) or not requirement['metric']
                or requirement['relation'] not in ('min', 'max') or type(requirement['threshold']) not in (int, float)
                or not math.isfinite(requirement['threshold'])):
            raise PlannerError('RECOVERY_CONFIGURATION_INVALID', 'Научное условие требует metric, min/max, конечный threshold и unit')
        physical_unit(requirement['unit'])
    scheduler = registry.resolve('scheduler', scenario)
    if not all(scheduler.spec.capabilities.get(key) for key in ('physical_checks', 'local_window', 'block_configuration_revalidation')):
        raise PlannerError('ENGINE_CAPABILITY_MISSING', 'Оценка recovery требует локального физического repair с перепроверкой блоков')


def _observe(schedule, registry, seed, requirements, control, *, at_s=None, rollout_recorder=None, context=None, evidence=None):
    """Вернуть малую сводку; execution/data/science освобождаются до следующего случая."""
    if control:
        control()
    with rollout_scope(rollout_recorder, schedule, seed, context or {},
                       evidence=evidence if evidence is not None else {}) as run:
        execution = run.call(registry.resolve('twin', schedule.scenario), 'simulate_nominal', schedule, seed=seed)
        if not execution.success:
            raise PlannerError('RECOVERY_EXECUTION_UNCONFIRMED', 'L3 не подтвердил исполнение восстановленного плана',
                               violations=[v.code for v in execution.feedback.violations], final_state=execution.final_state)
        if control:
            control()
        data = run.call(registry.resolve('observation', schedule.scenario), 'generate', execution, seed=seed)
        if control:
            control()
        science_engine = registry.resolve('science', schedule.scenario)
        options = {'retain_curve': False} if getattr(science_engine.spec, 'capabilities', {}).get('compact_ensemble_inference') else {}
        science = run.call(science_engine, 'infer', data, **options)
        return science_summary(execution, data, science, requirements, at_s=at_s)


def assess_antenna_recovery(schedule, registry, configuration, *, control=None, progress=None, rollout_recorder=None):
    """Проверить указанную recovery policy; исходный план и прошлое не изменяются."""
    validate_configuration(schedule.scenario, registry, configuration)
    require_checked(schedule)
    if schedule.diagnostics.get('check_level') != 'dynamics':
        raise PlannerError('PLAN_RECHECK_REQUIRED', 'Перед оценкой событий нужна полная проверка L2/L3')
    known_goals = {g.name for g in schedule.goals.get_items()}
    if any(set(case.get('goal_ids', [])) - known_goals for case in configuration['cases']):
        raise PlannerError('GOAL_UNKNOWN', 'Случай recovery ссылается на неизвестную цель')
    seed = configuration['seed']
    requirements = configuration.get('science_requirements', [])
    nominal_evidence = {}
    nominal = _observe(schedule, registry, seed, requirements, control, rollout_recorder=rollout_recorder,
                       context={'phase': 'recovery_nominal', 'changes': []}, evidence=nominal_evidence)
    scheduler = registry.resolve('scheduler', schedule.scenario)
    rows, total_probability = [], math.fsum(case['probability'] for case in configuration['cases'])
    for index, case in enumerate(configuration['cases']):
        if control:
            control()
        row = {'case': case['name'], 'weight': case['probability']/total_probability, 'event': deepcopy(case['event']),
               'repair_success': False, 'quality_pass': None, 'science_retention': None, 'retention_status': 'unknown',
               'changed_goal_count': None, 'time_to_first_science_s': None, 'science': None}
        phase, started = 'repair', perf_counter()
        draft = repaired = None
        try:
            draft, receipt = prepare_antenna_event(schedule, case['event'], release_future_locks=case.get('release_future_locks', False))
            from mission_planner.physics.antenna.antenna_network import network_availability
            row['network_availability'] = network_availability(draft.scenario, begin_s=receipt['at_s'], include_intervals=False)
            quantum = schedule.scenario.time_quantum_s
            window = case.get('window_s', [math.ceil(receipt['resume_s']/quantum)*quantum,
                                         math.floor(schedule.scenario.horizon_s/quantum)*quantum])
            row.update(at_s=receipt['at_s'], control_recovery_s=receipt['resume_s']-receipt['at_s'])
            if window[0] >= window[1] and 'window_s' not in case:
                from mission_planner.plugins.scheduler.checker import check_schedule
                repaired = check_schedule(draft, dynamics=True, revalidate_block_configuration=True)
            else:
                repaired = repair_antenna_event(draft, receipt, scheduler, window_s=window, goal_ids=case.get('goal_ids'))
            row['replanning_wall_s'] = perf_counter()-started
            row.update(repair_status=repaired.status, repair_success=repaired.status == 'FEASIBLE',
                       violations=[v.code for v in repaired.violations], gds_counters=repaired.diagnostics.get('gds_counters'),
                       candidate_schedule_hash=schedule_hash(repaired))
            if row['repair_success']:
                row['changed_goal_count'] = changed_goal_count(schedule, repaired, receipt['at_s'])
                phase = 'science'
                actual = _observe(repaired, registry, seed, requirements, control, at_s=receipt['at_s'],
                    rollout_recorder=rollout_recorder, context={'phase': 'recovery', 'case': case, 'changes': []}, evidence=row)
                row.update(science_comparison(nominal, actual, receipt['at_s']))
                row.update(quality_pass=actual['quality_pass'], science=actual)
        except PlannerError as error:
            if error.code in {'CANCELLED', 'COMPUTE_BUDGET', 'DEADLINE_EXCEEDED', 'PROVENANCE_INPUT_CHANGED',
                              'ENGINE_PROVENANCE_INVALID', 'ROLLOUT_CONTRACT_INVALID', 'ARTIFACT_CHANGED', 'ARTIFACT_CORRUPTED'}:
                raise
            row.update(error={'code': error.code, 'message': error.message, 'details': error.details}, error_phase=phase)
            if error.code == 'RECOVERY_EXECUTION_UNCONFIRMED':
                row['repair_success'] = False
        finally:
            row.setdefault('replanning_wall_s', perf_counter()-started)
            draft = repaired = None
        # Не сохранять большие ScheduleCandidate/telemetry/covariance в samples.
        rows.append(row)
        if progress:
            progress({'completed': index+1, 'total': len(configuration['cases']), 'case': case['name']})
    result = summarize_cases(rows, requirements)
    result.update(**({'nominal_rollout_ref': nominal_evidence['rollout_ref']} if nominal_evidence else {}),
                  schema='antenna-recovery-1.0', estimator='finite_weighted_event_scenarios', nominal=nominal, samples=rows,
                  schedule_hash=schedule_hash(schedule), configuration_hash=digest(configuration),
                  engines={kind: registry.resolve(kind, schedule.scenario).spec.to_dict() for kind in ('scheduler', 'twin', 'observation', 'science')},
                  policy={'scheduler': scheduler.spec.to_dict(), 'gds_options': deepcopy(schedule.scenario.config.get('gds', {})),
                          'seed': seed, 'independent_events_from_original': True, 'station_subset_search': False},
                  applicability=['Вероятности относятся к заданным альтернативным случаям и настроенному бюджету repair',
                                 'Время вычисления repair и физическое время до полезного наблюдения различаются',
                                 'Неподтверждённый поиск не доказывает физическую невозможность восстановления'] + nominal['applicability'])
    from mission_planner.physics.antenna.antenna_network import attach_network_availability
    return attach_network_availability(result, schedule.scenario)


def summarize_cases(rows, requirements):
    """Точные взвешенные итоги заданного набора; неизвестная science mass показана явно."""
    from mission_planner.plugins.twin.uncertainty import weighted_quantiles
    confirmed = math.fsum(r['weight'] for r in rows if r['repair_success'])
    science_rows = [r for r in rows if r['weight'] > 0 and r['science_retention'] is not None]
    science_mass = math.fsum(r['weight'] for r in science_rows)
    complete = all(r['science_retention'] is not None for r in rows if r['weight'] > 0)
    quality = math.fsum(r['weight'] for r in rows if r['quality_pass'] is True) if requirements else None
    unknown = math.fsum(r['weight'] for r in rows if r['quality_pass'] is None) if requirements else None
    mean = math.fsum(r['weight']*r['science_retention'] for r in science_rows) if complete else None
    p05 = weighted_quantiles([r['science_retention'] for r in science_rows], [r['weight'] for r in science_rows], [.05])['0.05'] if complete else None
    worst = min(r['science_retention'] for r in rows) if all(r['science_retention'] is not None for r in rows) else None
    result = {'confirmed_repair_probability': confirmed, 'confirmed_repair_cases': sum(r['repair_success'] for r in rows),
              'mean_science_retention': mean, 'p05_science_retention': p05, 'worst_case_science_retention': worst,
              'science_retention_known_probability_mass': science_mass,
              'quality_pass_probability_confirmed': quality, 'quality_unknown_probability_mass': unknown,
              'quality_status': 'evaluated' if requirements else 'not_requested',
              'total_replanning_wall_s': math.fsum(r['replanning_wall_s'] for r in rows),
              'mean_replanning_wall_s': math.fsum(r['weight']*r['replanning_wall_s'] for r in rows),
              'case_count': len(rows)}
    result['metric_units'] = {key: ('s' if key.endswith('_s') else '1') for key in result if key != 'quality_status'}
    return result
