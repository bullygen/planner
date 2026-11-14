"""Политика F0–F4 для всех сценариев без общего эвристического quality score.

F0 — checker, F1 — nominal twin, F2 — малый ансамбль, F3 — Monte Carlo,
F4 — high-confidence/rare-strata Monte Carlo. Выбор перспективного плана
остаётся явным действием пользователя или L1. После выбора число реализаций
увеличивается по заявленным размерам и порогам, с общими случайными числами.
"""

from mission_planner.app.extensions import assessment_mode
from mission_planner.domain.plans import require_checked
from mission_planner.errors import PlannerError
from mission_planner.plugins.twin.uncertainty import assess_ensemble
from mission_planner.plugins.twin.rollouts import rollout_scope

TIERS = ("F2", "F3", "F4")


def validate_assessment(scenario, registry, assessment):
    """Проверить единицы и sampling protocol до L2/F1 общего workflow."""
    from mission_planner.plugins.twin.parameter_sampling import prepare_sampling
    from mission_planner.plugins.twin.uncertainty import _validate_configuration, assessment_engines
    if not isinstance(assessment, dict) or set(assessment) - {"configuration", "fidelity_policy"} or "configuration" not in assessment:
        raise PlannerError("FIDELITY_POLICY_INVALID", "Нужны configuration и необязательная fidelity_policy")
    configuration = assessment["configuration"]
    if not isinstance(configuration, dict):
        raise PlannerError("STATISTICS_INVALID", "configuration должен быть объектом")
    mode = assessment_mode(registry, configuration)
    if mode is not None:
        if "fidelity_policy" in assessment:
            raise PlannerError("FIDELITY_POLICY_INVALID", "Конечный набор recovery cases не является адаптивным MC ансамблем")
        mode.validate(scenario, registry, configuration)
        return
    if "fidelity_policy" in assessment:
        policy = assessment["fidelity_policy"]
        stages = validate_policy(policy)
        if "confidence" in configuration or "samples_per_stratum" in configuration:
            raise PlannerError("FIDELITY_POLICY_INVALID", "Для adaptive assessment confidence и размеры задаются в policy")
        configuration = configuration | {"samples_per_stratum": stages[0]["samples_per_stratum"],
                                         "confidence": 1 - (1 - policy.get("confidence", .95)) / len(stages)}
    _validate_configuration(configuration)
    assessment_engines(scenario, registry, configuration)
    for plugin in registry.application_plugins():
        for validate in plugin.assessment_validators:
            validate(scenario, registry, configuration)
    prepare_sampling(configuration, scenario, registry)


def assess_configuration(schedule, registry, assessment, *, control=None, progress=None, rollout_recorder=None):
    """Одинаковый uncertainty protocol для операций, L1 и teacher labels."""
    validate_assessment(schedule.scenario, registry, assessment)
    mode = assessment_mode(registry, assessment["configuration"])
    recording = {'rollout_recorder': rollout_recorder} if rollout_recorder is not None else {}
    if mode is not None:
        return mode.run(schedule, registry, assessment["configuration"], control=control, progress=progress, **recording)
    if "fidelity_policy" in assessment:
        return assess_fidelity(schedule, registry, assessment["configuration"], assessment["fidelity_policy"],
                               control=control, progress=progress, **recording)
    return assess_ensemble(schedule, registry, assessment["configuration"], control=control, progress=progress, **recording)


def validate_policy(policy):
    """Все возможные статистические просмотры объявляются до получения выборки.

confidence — совместное покрытие success intervals всех этих просмотров
и fault strata для одного заранее выбранного плана. Оно не распространяется
на отбор лучшего плана по результатам того же случайного поиска L1.
"""
    allowed = {"stages", "confidence", "minimum_tier", "target_interval_width", "success_probability_threshold"}
    if set(policy) - allowed:
        raise PlannerError("FIDELITY_POLICY_INVALID", "Неизвестное поле политики fidelity")
    stages = policy.get("stages", [])
    if not stages or len(stages) > 3:
        raise PlannerError("FIDELITY_POLICY_INVALID", "Задайте от одного до трёх этапов F2/F3/F4")
    last_tier, last_count = -1, 0
    for stage in stages:
        if set(stage) != {"tier", "samples_per_stratum"} or stage.get("tier") not in TIERS:
            raise PlannerError("FIDELITY_POLICY_INVALID", "Этап содержит tier и samples_per_stratum")
        tier, count = TIERS.index(stage["tier"]), stage["samples_per_stratum"]
        if tier <= last_tier or type(count) is not int or count <= last_count:
            raise PlannerError("FIDELITY_POLICY_INVALID", "Уровни и размеры ансамбля должны возрастать")
        last_tier, last_count = tier, count
    if policy.get("minimum_tier", stages[0]["tier"]) not in {s["tier"] for s in stages}:
        raise PlannerError("FIDELITY_POLICY_INVALID", "minimum_tier должен присутствовать в stages")
    if not 0 < policy.get("confidence", .95) < 1:
        raise PlannerError("FIDELITY_POLICY_INVALID", "confidence должен лежать в (0,1)")
    for key in ("target_interval_width", "success_probability_threshold"):
        if key in policy and not 0 < policy[key] <= 1:
            raise PlannerError("FIDELITY_POLICY_INVALID", f"{key} должен лежать в (0,1]")
    return stages


def assess_fidelity(schedule, registry, configuration, policy, *, control=None, progress=None, rollout_recorder=None):
    """Новый F1 и расширяемый ансамбль; повторные samples не запускают L3 снова.

Покрытие при досрочной остановке обеспечено Bonferroni по конечному заранее
заданному числу просмотров (NIST prc473), а не fixed-N интервалом после
неограниченного optional stopping. Никакие отказы не resample-ятся.
"""
    require_checked(schedule)
    stages = validate_policy(policy)
    if "confidence" in configuration or "samples_per_stratum" in configuration:
        raise PlannerError("FIDELITY_POLICY_INVALID", "Для adaptive assessment confidence и размеры задаются только в policy")
    overall_confidence = policy.get("confidence", .95)
    look_confidence = 1 - (1 - overall_confidence) / len(stages)
    # Проверить sampling configuration до дорогого F1, даже если исполнение откажет.
    from mission_planner.plugins.twin.uncertainty import _validate_configuration, assessment_engines
    _validate_configuration(configuration | {"samples_per_stratum": stages[0]["samples_per_stratum"], "confidence": look_confidence})
    assessment_engines(schedule.scenario, registry, configuration)
    from mission_planner.plugins.twin.parameter_sampling import prepare_sampling
    prepare_sampling(configuration, schedule.scenario, registry, schedule=schedule)
    checked = registry.resolve("scheduler", schedule.scenario).check(schedule, twin=None, dynamics=False)
    require_checked(checked)
    if control:
        control()
    evidence = {}
    with rollout_scope(rollout_recorder, checked, checked.scenario.seed, {'phase': 'fidelity_nominal', 'changes': []},
                       evidence=evidence, key='nominal_rollout_ref') as run:
        nominal = run.call(registry.resolve('twin', checked.scenario), 'simulate_nominal', checked, checked.scenario.seed)
    if not nominal.success:
        result = {"fidelity": "F1", "nominal_success": False, "n_runs": 0, "twin_calls": 1, "samples": [],
                "metric_units": {"n_runs": "1", "twin_calls": "1", "success_probability": "1", "success_interval": "1"},
                "violations": [v.to_dict() for v in nominal.feedback.violations],
                **evidence, "stopping_reason": "nominal_failure", "success_probability": None,
                "success_interval": None, "fidelity_history": []}
        for plugin in registry.application_plugins():
            for annotate in plugin.assessment_annotations:
                result = annotate(result, checked.scenario)
        return result
    cache, history = {}, []
    minimum = policy.get("minimum_tier", stages[0]["tier"])
    result = None
    for stage in stages:
        config = configuration | {"samples_per_stratum": stage["samples_per_stratum"], "confidence": look_confidence}
        result = assess_ensemble(checked, registry, config, control=control, progress=progress, _sample_cache=cache,
                                 rollout_recorder=rollout_recorder)
        low, high = result["success_interval"]
        reasons = []
        if TIERS.index(stage["tier"]) < TIERS.index(minimum):
            reasons.append("minimum_tier")
        if "target_interval_width" in policy and high - low > policy["target_interval_width"]:
            reasons.append("interval_width")
        threshold = policy.get("success_probability_threshold")
        if threshold is not None and low < threshold <= high:
            reasons.append("threshold_unresolved")
        if "target_interval_width" not in policy and threshold is None:
            reasons.append("all_configured_stages")
        history.append({**stage, "n_runs": result["n_runs"], "new_runs": result["new_runs"],
                        "success_interval": result["success_interval"], "promotion_reasons": reasons})
        result.update(fidelity=stage["tier"], nominal_success=True)
        if not reasons:
            break
    low, high = result["success_interval"]
    threshold = policy.get("success_probability_threshold")
    decision = "not_requested" if threshold is None else "accepted" if low >= threshold else "rejected" if high < threshold else "inconclusive"
    result.update(confidence=overall_confidence, per_look_confidence=look_confidence,
                  **evidence,
                  twin_calls=result["twin_calls"] + 1,
                  confidence_scope="Совместно по объявленным этапам и strata одного фиксированного плана",
                  fidelity_history=history, decision=decision,
                  stopping_reason="precision_reached" if not history[-1]["promotion_reasons"] else "stage_budget_exhausted",
                  planned_statistical_looks=len(stages), new_runs=sum(h["new_runs"] for h in history))
    return result
