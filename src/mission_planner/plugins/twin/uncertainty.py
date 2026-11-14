"""Общие случайные числа, ковариации аппаратуры и стратифицированные отказы.

Сквозной уровень L3/L4: antennaarray, spacecraft, svlbi. Общие MC/CI/CVaR не
предполагают наличие АКБ. Ветки удаления станций и EOP bias/coverage отмечены
отдельно и применяются только к antennaarray; twin/science берутся из registry.

Частоты отказов не назначаются программой: probabilities приходят из модели
надёжности проекта. Редкие strata получают собственную выборку; статистика
взвешивается их исходными вероятностями, а не частотой искусственного oversampling.
"""

from copy import deepcopy
from collections import Counter
import math

import numpy as np

from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.physics.statistics.statistics import binomial_interval
from mission_planner.physics.statistics.statistics import gaussian_factor
from mission_planner.physics.units import convert_value, converted_values, physical_unit
from mission_planner.plugins.outer.optimization.nsga import assign_path
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.storage.local_project_store import digest
from mission_planner.plugins.twin.rollouts import rollout_scope


def exposure_seconds(schedule, observation, executed_actions=None):
    """Экспозиция выбранных L4 либо L3 действий; один ID учитывается один раз.

Это длительность исполнения, не sensitivity и не число независимых измерений.
Частичная экспозиция сохраняется; пригодность данных дополнительно оценивает L4.
"""
    if not callable(getattr(observation, "exposure_actions", None)):
        raise PlannerError("EXPOSURE_CONTRACT_MISSING", "Выбранный L4 или L3 должен объявить exposure_actions")
    ids = observation.exposure_actions(schedule)
    history = []
    if schedule.scenario.scenario == 'antennaarray':
        from mission_planner.plugins.twin.antenna.antenna_execution import completed_history_actions
        history = completed_history_actions(schedule.scenario)
    planned = {a.name: a for a in [*history, *schedule.actions]}
    if len(ids) != len(set(ids)) or not set(ids) <= planned.keys():
        raise PlannerError("EXPOSURE_CONTRACT_INVALID", "L4 вернул повторные или неизвестные ID экспозиций")
    if executed_actions is None:
        return sum(planned[key].duration_s for key in ids)
    actual = {a.name: a for a in executed_actions}
    if len(actual) != len(executed_actions):
        raise PlannerError("EXPOSURE_CONTRACT_INVALID", "Twin повторил ID исполненного действия")
    if any(actual[key].duration_s > planned[key].duration_s + 1e-8 for key in set(ids) & actual.keys()):
        raise PlannerError("EXPOSURE_CONTRACT_INVALID", "Исполненная экспозиция длиннее запланированной")
    return sum(actual[key].duration_s for key in set(ids) & actual.keys())


def assessment_engines(scenario, registry, configuration):
    """Разрешить только выбранные уровни; научные условия требуют полного L4.

    Без L4 оцениваются исполнение и потеря длительности наблюдений, выбранных
    методом exposure_actions двойника. Научная пригодность остаётся неизвестной.
    """
    selected = {kind: bool(getattr(scenario.profile, kind)) for kind in ('observation', 'science')}
    if selected['observation'] != selected['science']:
        raise PlannerError('SCIENCE_PROFILE_INCOMPLETE', 'Для L4 выберите генератор и обработчик вместе')
    if not selected['science'] and (configuration.get('science_requirements') or configuration.get('science_degradation')):
        raise PlannerError('SCIENCE_REQUIRED', 'Научные критерии ансамбля требуют включённого L4')
    return {kind: registry.resolve(kind, scenario) for kind in ('twin', 'observation', 'science')
            if kind == 'twin' or selected[kind]}


def weighted_quantiles(values, weights, probabilities):
    """Обратная взвешенная эмпирическая CDF; без интерполяции неизвестных margin."""
    order = np.argsort(values)
    values, weights = np.asarray(values)[order], np.asarray(weights)[order]
    active = weights > 0
    values, weights = values[active], weights[active]
    cumulative = np.cumsum(weights) / weights.sum()
    return {str(q): float(values[min(np.searchsorted(cumulative, q), len(values) - 1)]) for q in probabilities}


def _validate_configuration(configuration):
    """Ошибки протокола обнаруживаются до первого дорогого физического запуска."""
    allowed = {"samples_per_stratum", "seed", "confidence", "cvar_alpha", "quantile_probabilities", "margins",
               "science_requirements", "science_degradation", "fault_strata", "parameters", "parameter_covariance", "remove_failed_stations"}
    if set(configuration) - allowed:
        raise PlannerError("STATISTICS_INVALID", "Неизвестное поле uncertainty configuration")
    from mission_planner.plugins.science.degradation import validate_comparisons
    validate_comparisons(configuration)
    if type(configuration.get('remove_failed_stations', False)) is not bool:
        raise PlannerError('STATISTICS_INVALID', 'remove_failed_stations должно быть bool')
    if type(configuration.get("samples_per_stratum")) is not int or configuration["samples_per_stratum"] < 1:
        raise PlannerError("STATISTICS_INVALID", "samples_per_stratum должен быть положительным целым")
    if type(configuration.get("seed")) is not int or configuration["seed"] < 0:
        raise PlannerError("STATISTICS_INVALID", "seed должен быть неотрицательным целым")
    if not 0 < configuration.get("confidence", .95) < 1 or not 0 <= configuration.get("cvar_alpha", .95) < 1:
        raise PlannerError("STATISTICS_INVALID", "confidence ∈ (0,1), cvar_alpha ∈ [0,1)")
    quantiles = configuration.get("quantile_probabilities", [.05, .5, .95])
    if not quantiles or any(not math.isfinite(q) or not 0 <= q <= 1 for q in quantiles):
        raise PlannerError("STATISTICS_INVALID", "Вероятности квантилей должны лежать в [0,1]")
    margins = configuration.get("margins", [])
    if len({m["name"] for m in margins}) != len(margins):
        raise PlannerError("MARGIN_INVALID", "Имена инженерных запасов должны быть уникальными")
    for margin in margins:
        physical_unit(margin.get("unit"))
        bounds = [margin[k] for k in ("lower", "upper") if k in margin]
        if not margin.get("field") or not margin.get("unit") or not bounds or not all(math.isfinite(x) for x in bounds):
            raise PlannerError("MARGIN_INVALID", "Нужны поле телеметрии, единица и конечная lower/upper граница")
        if len(bounds) == 2 and bounds[0] >= bounds[1]:
            raise PlannerError("MARGIN_INVALID", "lower должна быть меньше upper")
    requirements = configuration.get("science_requirements", [])
    if not isinstance(requirements, list) or any(not isinstance(item, dict) for item in requirements):
        raise PlannerError("SCIENCE_REQUIREMENT_INVALID", "science_requirements должен быть списком условий")
    for requirement in requirements:
        if (not requirement.get("metric") or requirement.get("relation") not in ("min", "max")
                or type(requirement.get("threshold")) not in (int, float) or not math.isfinite(requirement["threshold"])):
            raise PlannerError("SCIENCE_REQUIREMENT_INVALID", "Задайте metric, min/max, unit и конечный threshold")
        physical_unit(requirement.get("unit"))
    strata = configuration.get("fault_strata", [{"name": "nominal", "probability": 1., "changes": []}])
    if (not isinstance(strata, list) or any(not isinstance(s, dict) or set(s)-{'name', 'probability', 'changes', 'failures'}
            or not isinstance(s.get('name'), str) or not s['name'] or type(s.get('probability')) not in (int, float)
            or not isinstance(s.get('changes', []), list) or not isinstance(s.get('failures', []), list) for s in strata)):
        raise PlannerError('FAULT_PROBABILITIES_INVALID', 'Страта требует name, probability, необязательные changes и failures')
    for stratum in strata:
        if any(not isinstance(change, dict) or set(change) != {'path', 'value'} or not isinstance(change['path'], list)
               or not change['path'] or any(type(key) not in (str, int) for key in change['path']) for change in stratum.get('changes', [])):
            raise PlannerError('FAULT_CHANGE_INVALID', 'Изменение требует path из ключей/индексов и value')
    probabilities = np.array([s["probability"] for s in strata], dtype=float)
    if (not strata or len({s["name"] for s in strata}) != len(strata) or np.any(probabilities < 0)
            or not np.isfinite(probabilities).all() or not np.isclose(probabilities.sum(), 1., atol=1e-12, rtol=0)):
        raise PlannerError("FAULT_PROBABILITIES_INVALID", "Имена strata уникальны; вероятности несовместных strata дают 1")
    from mission_planner.plugins.twin.parameter_sampling import validate_distribution
    validate_distribution(configuration)


def _margins(execution, specifications):
    """Минимальное расстояние до заданных границ на фактической sampled telemetry."""
    result = {}
    for spec in specifications:
        samples = converted_values((row[spec["field"]] for row in execution.telemetry if spec["field"] in row),
                                   execution.telemetry_units.get(spec["field"]), spec["unit"], field=spec["field"])
        low, high = math.inf, -math.inf
        for value in samples:
            low, high = min(low, value), max(high, value)
        if low == math.inf:
            result[spec["name"]] = None
            continue
        distances = []
        if "lower" in spec:
            distances.append(low - spec["lower"])
        if "upper" in spec:
            distances.append(spec["upper"] - high)
        result[spec["name"]] = float(min(distances))
    return result


def weighted_cvar(losses, weights, alpha=.95):
    """CVaR верхних (1−alpha) потерь с дробной массой на quantile, Rockafellar–Uryasev."""
    losses, weights = np.asarray(losses, dtype=float), np.asarray(weights, dtype=float)
    if not 0 <= alpha < 1 or len(losses) == 0 or losses.shape != weights.shape or np.any(weights < 0) or not np.isfinite([losses, weights]).all() or weights.sum() <= 0:
        raise PlannerError("STATISTICS_INVALID", "Некорректная взвешенная выборка CVaR")
    weights = weights / weights.sum()
    remaining, value = 1 - alpha, 0.
    for index in np.argsort(losses)[::-1]:
        mass = min(remaining, weights[index])
        value += mass * losses[index]
        remaining -= mass
        if remaining <= 1e-15:
            break
    return float(value / (1 - alpha))


def fault_variant(schedule, changes, *, remove_failed_stations=False, failures=None, registry=None):
    """Изменить конкретные входы; degraded network явно меняет состав scan и goal."""
    require_checked(schedule)
    variant = schedule.clone()
    if failures:
        from mission_planner.plugins.twin.fault_dispatch import selected_model
        if registry is None:
            from mission_planner.app.registry import default_registry
            registry = default_registry()
        model = selected_model(variant.scenario, registry)
        model.validate_named_failures(variant.scenario, registry,
            {'fault_strata': [{'failures': failures, 'changes': changes}]}, schedule=variant)
        model.apply_failures(variant, failures)
    for change in changes:
        assign_path(variant.scenario.config, change["path"], deepcopy(change["value"]))
    if remove_failed_stations and variant.scenario.scenario == "antennaarray":
        from mission_planner.physics.antenna.antenna import available
        from mission_planner.physics.antenna.antenna import observing_available
        stations = {s['station_id']: s for s in variant.scenario.config['stations']}
        failed = {s["station_id"] for s in variant.scenario.config["stations"] if not s.get("available", True)}
        for goal in variant.goals.get_items():
            goal.resources = [s for s in goal.resources if s not in failed]
        for action in variant.actions:
            action.resources = [s for s in action.resources if s not in failed]
            if action.kind == 'science_scan':
                action.resources = [s for s in action.resources if
                    available(stations[s], action.start_s, action.get_end_s()) and
                    observing_available(stations[s], action.start_s, action.get_end_s())]
                variant.goals.get(action.goal_id).resources = list(action.resources)
    # Structural certificate позволяет L3 исполнить вариант с физическими
    # отказами. Он не выдаётся пользователю как nominal feasibility verdict.
    # Конфигурационный сертификат блока не переиспользуется: каждая реализация
    # проходит новый L3 и те же measured envelopes. Неизменность внутренних
    # действий, constraints, bounds и frozen hashes проверяются по-прежнему.
    return check_schedule(variant, dynamics=False, revalidate_block_configuration=True)


def _science_reference(schedule, registry, seed, specs, row, *, unchanged, rollout_recorder=None):
    """Парный номинальный L3/L4; хранить только скаляры, не второй ряд телеметрии.

Для неизменённого nominal sample используется уже вычисленный результат.
Прочие реализации получают независимый запуск исходного плана с тем же seed.
Ошибки reference не превращаются в нулевую науку и не меняют execution_success.
"""
    from mission_planner.plugins.science.degradation import metric_snapshot, compare
    row.setdefault('reference_execution_success', None)
    reference = metric_snapshot(None, specs)
    if unchanged:
        if row.get('rollout_ref') is not None:
            row['reference_rollout_ref'] = row['rollout_ref']
        if row['execution_success']:
            reference = metric_snapshot(row['science'], specs)
    else:
        row['reference_twin_called'] = True
        try:
            with rollout_scope(rollout_recorder, schedule, seed,
                    {'phase': 'reference', 'stratum': row['stratum'], 'sample': row['sample'], 'changes': []},
                    evidence=row, key='reference_rollout_ref') as run:
                nominal = run.call(registry.resolve('twin', schedule.scenario), 'simulate_nominal', schedule.clone(), seed=seed)
                row['reference_execution_success'] = nominal.success
                if not nominal.success:
                    raise PlannerError('SCIENCE_REFERENCE_UNCONFIRMED', 'Номинальный L3 не подтвердил исполнение исходного плана')
                data = run.call(registry.resolve('observation', schedule.scenario), 'generate', nominal, seed=seed)
                engine = registry.resolve('science', schedule.scenario)
                options = {'retain_curve': False} if getattr(engine.spec, 'capabilities', {}).get('compact_ensemble_inference') else {}
                science = run.call(engine, 'infer', data, **options)
                reference = metric_snapshot({'metrics': science.metrics, 'metric_units': science.metric_units}, specs)
        except (PlannerError, ValueError) as error:
            if isinstance(error, PlannerError) and (error.code.startswith('UNIT_') or error.code in
                    ('METRIC_VALUE_INVALID', 'CANCELLED', 'COMPUTE_BUDGET_EXHAUSTED', 'PROVENANCE_INPUT_CHANGED',
                     'ENGINE_PROVENANCE_INVALID', 'ROLLOUT_CONTRACT_INVALID', 'ARTIFACT_CHANGED', 'ARTIFACT_CORRUPTED')):
                raise
            row['reference_error'] = str(error)
    row['science_degradation'] = compare(reference, metric_snapshot(row['science'], specs), specs)


def assess_ensemble(schedule, registry, configuration, *, control=None, progress=None, _sample_cache=None, rollout_recorder=None):
    """MC/rare-strata: execution probability, CIs, exposure CVaR и EOP bias/std/RMSE/coverage."""
    require_checked(schedule)
    _validate_configuration(configuration)
    engines = assessment_engines(schedule.scenario, registry, configuration)
    from mission_planner.plugins.twin.parameter_sampling import prepare_sampling
    base, sampling = prepare_sampling(configuration, schedule.scenario, registry, schedule=schedule)
    count = configuration["samples_per_stratum"]
    comparisons = configuration.get('science_degradation', [])
    seed, confidence = int(configuration["seed"]), float(configuration.get("confidence", .95))
    strata = configuration.get("fault_strata", [{"name": "nominal", "probability": 1., "changes": []}])
    # Общий fallback факторизуется один раз; conditional имеет свою матрицу.
    # Матрицы не копируются в sample rows или cache.
    transforms, factors = base[2], {}
    for plan in sampling:
        parameters, covariance, _ = plan['prepared']
        if parameters and id(covariance) not in factors:
            factors[id(covariance)] = gaussian_factor(covariance)
    observation = engines.get('observation')
    exposure_model = observation if observation is not None else engines['twin']
    total_exposure = exposure_seconds(schedule, exposure_model)
    if total_exposure <= 0:
        raise PlannerError("STATISTICS_INVALID", "Нет запланированной экспозиции")
    sample_cache = {} if _sample_cache is None else _sample_cache
    model = {k: v for k, v in configuration.items() if k not in
             ("samples_per_stratum", "confidence", "cvar_alpha", "quantile_probabilities")}
    model_hash = digest(model)
    cache_context = digest({"schedule": schedule_hash(schedule), "model": model,
                            "engines": [engine.spec.to_dict() for engine in engines.values()]})
    rows, summaries, comparisons_by_stratum = [], [], []
    new_runs = 0
    interval_low, interval_high, success_probability = 0., 0., 0.
    for stratum_index, stratum in enumerate(strata):
        sampling_plan = sampling[stratum_index]
        parameters, covariance, _ = sampling_plan['prepared']
        factor = factors.get(id(covariance))
        local = []
        for index in range(count):
            if control:
                control()
            # Stream зависит только от protocol seed, stratum и sample, никогда от плана.
            sample_seed = np.random.SeedSequence([seed, stratum_index, index])
            parameter_seed, observation_seed = sample_seed.spawn(2)
            run_seed = int(observation_seed.generate_state(1)[0])
            changes = deepcopy(stratum.get("changes", []))
            parameter_sampling = None
            if parameters:
                rng = np.random.default_rng(parameter_seed)
                # JSON-паспорт исходного потока: seed исполнения относится к другой
                # ветви. Список spawn_key одинаков до и после сохранения в CAS.
                parameter_sampling = {
                    'seed_sequence': {**parameter_seed.state,
                                      'spawn_key': list(parameter_seed.spawn_key)},
                    'bit_generator': type(rng.bit_generator).__name__,
                    'numpy_version': np.__version__,
                    'distribution': 'standard_normal', 'size': len(parameters),
                }
                draw = rng.standard_normal(len(parameters)) @ factor.T
                for parameter, delta in zip(parameters, draw, strict=True):
                    changes.append({"path": parameter["path"], "value": parameter["mean"] + float(delta)})
            row = {"stratum": stratum["name"], "sample": index, "weight": stratum["probability"] / count,
                   "seed": run_seed, "parameter_sampling": parameter_sampling,
                   "success": False, "execution_success": False, "loss_exposure_fraction": 1.,
                   "science": None, "margins": {}, "failure_modes": [], "changes": changes, "twin_called": False,
                   "reference_twin_called": False}
            cache_key = (cache_context, stratum_index, index)
            if cache_key in sample_cache:
                row = deepcopy(sample_cache[cache_key]) | {"weight": stratum["probability"] / count}
            else:
                new_runs += 1
                try:
                    variant = fault_variant(schedule, changes, remove_failed_stations=configuration.get("remove_failed_stations", False),
                                            failures=sampling_plan['failures'], registry=registry)
                    if schedule.scenario.scenario == 'antennaarray':
                        from mission_planner.physics.antenna.antenna_network import network_availability
                        row['network_availability'] = network_availability(variant.scenario, include_intervals=False)
                    if variant.status != "FEASIBLE":
                        row["violations"] = [v.to_dict() for v in variant.violations]
                        row["failure_modes"] = sorted({v.code for v in variant.violations})
                    else:
                        row["twin_called"] = True
                        with rollout_scope(rollout_recorder, variant, run_seed,
                                {'phase': 'sample', 'stratum': stratum['name'], 'sample': index,
                                 'protocol_seed': seed, 'parameter_sampling': parameter_sampling,
                                 'changes': changes, 'failures': sampling_plan['failures']}, evidence=row) as run:
                            execution = run.call(registry.resolve('twin', variant.scenario), 'simulate_nominal', variant, seed=run_seed)
                            row["success"] = row["execution_success"] = execution.success
                            row["loss_exposure_fraction"] = max(0., 1 - exposure_seconds(schedule, exposure_model, execution.executed_actions) / total_exposure)
                            row["violations"] = [v.to_dict() for v in execution.feedback.violations]
                            row["failure_modes"] = sorted({v.code for v in execution.feedback.violations})
                            if not execution.success and not row["failure_modes"]:
                                row["failure_modes"].append("TWIN_UNCONFIRMED")
                            row["margins"] = _margins(execution, configuration.get("margins", []))
                            if observation is not None:
                                data = run.call(observation, 'generate', execution, seed=run_seed)
                                hook = getattr(observation, 'observation_assessment', None)
                                if callable(hook):
                                    assessment = hook(execution, data)
                                    row['observation_success'] = None
                                    if assessment is not None:
                                        if not isinstance(assessment, dict):
                                            raise PlannerError('EXPOSURE_CONTRACT_INVALID', 'L4 observation_assessment должен вернуть словарь или None')
                                        status, seconds = assessment.get('success'), assessment.get('usable_exposure_s')
                                        physical = exposure_seconds(schedule, observation, execution.executed_actions)
                                        if (status is not None and type(status) is not bool or type(seconds) not in (int, float)
                                                or not math.isfinite(seconds) or seconds < 0 or seconds > physical + 1e-9):
                                            raise PlannerError('EXPOSURE_CONTRACT_INVALID', 'L4 должен вернуть статус и пригодную экспозицию в пределах физически исполненной')
                                        row['observation_success'] = status
                                        row['loss_exposure_fraction'] = max(0., 1-seconds/total_exposure)
                                        if status is False:
                                            row['success'] = False
                                            row['failure_modes'].append('OBSERVATION_DATA_UNAVAILABLE')
                                elif getattr(observation.spec, 'capabilities', {}).get('scan_observation_masks'):
                                    # Скан может завершить движение, но не дать пригодной задержки.
                                    # Маска L4 не откатывает q/v и телеметрию физического L3.
                                    usable = {record['scan_id'] for record in data.records}
                                    selected = set(observation.exposure_actions(schedule))
                                    physical_scans = [a for a in execution.executed_actions if a.name in selected]
                                    if not usable <= {a.name for a in physical_scans}:
                                        raise PlannerError('EXPOSURE_CONTRACT_INVALID', 'L4 ссылается на неисполненный scan')
                                    row['observation_success'] = all(a.name in usable for a in physical_scans) if physical_scans else None
                                    row['loss_exposure_fraction'] = max(0., 1-exposure_seconds(schedule, observation,
                                        [a for a in physical_scans if a.name in usable])/total_exposure)
                                    if row['observation_success'] is False:
                                        row['success'] = False
                                        row['failure_modes'].append('SCAN_OBSERVATION_FAILURE')
                                science_engine = registry.resolve("science", variant.scenario)
                                options = {'retain_curve': False} if getattr(science_engine.spec, 'capabilities', {}).get('compact_ensemble_inference') else {}
                                science = run.call(science_engine, 'infer', data, **options)
                                row["science"] = science.to_dict()
                                for requirement in configuration.get("science_requirements", []):
                                    value = science.metrics.get(requirement["metric"])
                                    if type(value) not in (int, float) or not math.isfinite(value):
                                        raise PlannerError("SCIENCE_METRIC_UNAVAILABLE", "Не получена метрика условия успеха")
                                    value = convert_value(value, science.metric_units.get(requirement["metric"]),
                                                          requirement["unit"], field=requirement["metric"])
                                    accepted = value >= requirement["threshold"] if requirement["relation"] == "min" else value <= requirement["threshold"]
                                    if not accepted:
                                        row["success"] = False
                                        row["failure_modes"].append("SCIENCE_CRITERION:" + requirement["metric"])
                except (PlannerError, ValueError) as error:
                    if isinstance(error, PlannerError) and (error.code.startswith("UNIT_") or error.code in
                            ("METRIC_VALUE_INVALID", "EXPOSURE_CONTRACT_INVALID", "CANCELLED", "COMPUTE_BUDGET_EXHAUSTED",
                             "PROVENANCE_INPUT_CHANGED", "ENGINE_PROVENANCE_INVALID", "ROLLOUT_CONTRACT_INVALID", "ARTIFACT_CHANGED", "ARTIFACT_CORRUPTED")):
                        # Ошибка единиц не является sampled отказом аппаратуры.
                        raise
                    # Не усекать распределение и не повторять неудачные Gaussian draws.
                    row["success"] = False
                    row["model_error"] = str(error)
                    row["failure_modes"].append(getattr(error, "code", "MODEL_ERROR"))
                # Не держать телеметрию/visibility-массивы fault run во время
                # следующего native запуска парного nominal reference.
                execution = data = science = variant = None
                if comparisons:
                    if control:
                        control()
                    row['reference_seed'] = int(observation_seed.generate_state(1)[0])
                    unchanged = not changes and not stratum.get('failures') and not configuration.get('remove_failed_stations', False)
                    if unchanged:
                        row['reference_execution_success'] = row['execution_success']
                    _science_reference(schedule, registry, row['reference_seed'], comparisons, row, unchanged=unchanged, rollout_recorder=rollout_recorder)
                sample_cache[cache_key] = deepcopy(row)
            row['failures'] = deepcopy(sampling_plan['failures'])
            if sampling_plan['conditional']:
                row['failure_configuration_ref'] = {'stratum': stratum['name'], 'model_hash': model_hash}
            local.append(row)
            rows.append(row)
            if progress:
                progress({"completed": len(rows), "total": count * len(strata), "stratum": stratum["name"]})
        successes = sum(r["success"] for r in local)
        # Bonferroni обеспечивает совместное покрытие для суммы strata intervals.
        interval = binomial_interval(successes, count, 1 - (1 - confidence) / len(strata))
        probability = float(stratum["probability"])
        success_probability += probability * successes / count
        interval_low += probability * interval[0]
        interval_high += probability * interval[1]
        summary = {"name": stratum["name"], "probability": probability, "successes": successes,
                   "samples": count, "conditional_success_interval": interval}
        from mission_planner.plugins.twin.failure_comparison import group as comparison_group
        comparisons_by_stratum.append(comparison_group(stratum['name'], probability, local, comparisons, interval=interval))
        if schedule.scenario.scenario == 'antennaarray':
            from mission_planner.physics.antenna.antenna_network import summarize_network_samples
            summary.update(summarize_network_samples(local))
        summaries.append(summary)
    # Только ПВЗ-контракт имеет estimate/truth/covariance параметров xp/yp/UT1.
    inference = {}
    if schedule.scenario.scenario == "antennaarray":
        from mission_planner.plugins.science.antenna.antenna_statistics import summarize_eop_errors
        inference = summarize_eop_errors(rows, confidence)
    result = {"success_probability": success_probability, "success_interval": [interval_low, interval_high],
              "metric_units": {"success_probability": "1", "success_interval": "1", "confidence": "1",
                               "cvar_exposure_loss": "1", "planned_exposure_s": "s",
                               "n_runs": "1", "new_runs": "1", "twin_calls": "1", "reference_twin_calls": "1"},
              "confidence": confidence, "strata": summaries, "inference": inference, "samples": rows,
              "cvar_exposure_loss": weighted_cvar([r["loss_exposure_fraction"] for r in rows], [r["weight"] for r in rows], configuration.get("cvar_alpha", .95)),
              "sampling_protocol": {"seed": seed, "common_random_numbers": True, "scheme": "stratified_gaussian_units_v2",
                                    "parameter_transform": transforms, "covariance_transform": "D C D^T"},
              "science_enabled": observation is not None,
              "exposure_scope": "L4_selected_observations" if observation is not None else "L3_observation_execution",
              "data_latency": schedule.scenario.config.get("data_latency", {"status": "not_modeled"})}
    from mission_planner.plugins.twin.failure_comparison import report as comparison_report
    result['failure_comparison'] = comparison_report(schedule_hash(schedule), 'stratified_monte_carlo', comparisons, comparisons_by_stratum)
    if any(plan['conditional'] for plan in sampling):
        result['sampling_protocol'].update(scheme='stratified_conditional_gaussian_units_v1',
            strata_parameter_transforms=[{'stratum': stratum['name'], 'conditional_override': plan['conditional'],
                'parameter_transform': plan['prepared'][2]} for stratum, plan in zip(strata, sampling, strict=True)])
    if any(stratum.get('failures') for stratum in strata):
        from mission_planner.plugins.twin.fault_dispatch import selected_model
        result['failure_model_registry'] = selected_model(schedule.scenario, registry).failure_catalogue()
    failures = Counter(code for row in rows for code in set(row["failure_modes"]))
    reference_calls = sum(r['reference_twin_called'] for r in rows)
    result.update(n_runs=len(rows), new_runs=new_runs, twin_calls=sum(r["twin_called"] for r in rows) + reference_calls,
                  reference_twin_calls=reference_calls, estimator="stratified_monte_carlo",
                  uncertainty_model_hash=model_hash, failure_mode_counts=dict(failures),
                  planned_exposure_s=total_exposure, margin_quantiles={}, cvar_margin={},
                  worst_cases=[{k: r[k] for k in ("stratum", "sample", "weight", "loss_exposure_fraction", "failure_modes", "changes", "margins")}
                               for r in sorted(rows, key=lambda r: (-r["loss_exposure_fraction"], r["stratum"], r["sample"]))[:10]])
    if comparisons:
        from mission_planner.plugins.science.degradation import summarize
        details, metrics, units = summarize(rows, comparisons, alpha=configuration.get('cvar_alpha', .95),
                                           probabilities=configuration.get('quantile_probabilities', [.05, .5, .95]))
        result.update(metrics)
        result['metric_units'].update(units)
        result['science_degradation'] = details
        result['sampling_protocol']['science_reference'] = {
            'schedule_hash': schedule_hash(schedule), 'mode': 'paired_unperturbed_plan',
            'same_observation_seed': True, 'nominal_sample_reused': True,
            'coupling_scope': 'Одинаковый seed; соответствие отдельных шумовых компонент определяет L4-плагин'}
    for spec in configuration.get("margins", []):
        key = spec["name"]
        usable = [r for r in rows if r["margins"].get(key) is not None and r["weight"] > 0]
        values, weights = [r["margins"][key] for r in usable], [r["weight"] for r in usable]
        result["margin_quantiles"][key] = {"unit": spec["unit"], "available_probability_mass": sum(weights),
            "conditioning": "Реализации с доступной конечной sampled telemetry",
            "values": weighted_quantiles(values, weights, configuration.get("quantile_probabilities", [.05, .5, .95])) if usable else {}}
        # Нижний хвост запасов = минус CVaR верхнего хвоста отрицательных запасов.
        result["cvar_margin"][key] = {"unit": spec["unit"], "value": -weighted_cvar(-np.asarray(values), weights, configuration.get("cvar_alpha", .95)) if usable else None,
                                    "available_probability_mass": sum(weights)}
    from mission_planner.physics.antenna.antenna_network import attach_network_availability
    return attach_network_availability(result, schedule.scenario)
