"""L2 spacecraft/svlbi: автоматическая вставка разгрузок на явной сетке.

Поиск не моделирует скорость накопления момента. Насыщение, полноту разгрузки,
Δv, стабилизацию и весь suffix подтверждает L3. Антенная сеть не использует
этот модуль. Порядок сетки — явно выбранная политика перебора, не метрика науки.
"""

import itertools
import math

from mission_planner.domain import Goals, ScheduleCandidate, TimeWindow, Violation
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.spacecraft.propulsion_actions import dump_and_stabilize
from mission_planner.plugins.scheduler.spacecraft.propulsion_actions import stabilization_after_dump


def configuration(intent, quantum, *, window=None):
    """Проверить конечную область поиска и физический контракт пары до native вызовов."""
    config = intent.scenario.config["momentum_management"]
    if intent.scenario.scenario not in ("spacecraft", "svlbi"):
        raise PlannerError("MOMENTUM_SCENARIO_INVALID", "Разгрузка применима только к spacecraft/svlbi")
    if not isinstance(config, dict) or config.get("selection_order") != "first_feasible_in_grid_order":
        raise PlannerError("MOMENTUM_CONFIG_INVALID", "Задайте selection_order=first_feasible_in_grid_order")
    if intent.scenario.config.get("transition", {}).get("idle_hold_parameters") is None:
        raise PlannerError("MOMENTUM_HOLD_REQUIRED", "Задайте transition.idle_hold_parameters для удержания перед разгрузкой")
    for key in ("max_dumps", "max_candidates", "max_duration_updates"):
        if type(config.get(key)) is not int or not 1 <= config[key] <= 10000:
            raise PlannerError("MOMENTUM_CONFIG_INVALID", f"{key} должен быть целым в [1,10000]")
    for key, allow_zero in (("start_grid_s", True), ("duration_grid_s", False)):
        values = config.get(key)
        if (not isinstance(values, list) or not values or len(values) > 10000 or
                any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 or
                    (not allow_zero and v == 0) or
                    abs(v / intent.scenario.time_quantum_s - round(v / intent.scenario.time_quantum_s)) > 1e-8
                    for v in values) or len(set(values)) != len(values)):
            raise PlannerError("MOMENTUM_CONFIG_INVALID", f"{key}: нужны разные конечные значения на сетке сценария")
    horizon = intent.scenario.horizon_s
    scope = intent.decisions.get("refinement_scope")
    if scope is not None:
        if (not isinstance(scope, dict) or window is None
                or type(scope.get("full_horizon_s")) not in (int, float)
                or not math.isfinite(scope["full_horizon_s"]) or scope["full_horizon_s"] < horizon
                or scope.get("window_s") != [window.start_s, window.end_s]
                or window.end_s != horizon):
            raise PlannerError("MOMENTUM_DECISION_INVALID", "refinement_scope должен соответствовать текущему окну и полному горизонту")
        horizon = scope["full_horizon_s"]
    if any(t >= horizon for t in config["start_grid_s"]):
        raise PlannerError("MOMENTUM_CONFIG_INVALID", "Старт разгрузки должен находиться внутри горизонта")
    choices = intent.decisions.get("dump_start_indices", [])
    if (not isinstance(choices, list) or any(type(i) is not int or not -1 <= i < len(config["start_grid_s"]) for i in choices)
            or len([i for i in choices if i >= 0]) != len(set(i for i in choices if i >= 0))):
        raise PlannerError("MOMENTUM_DECISION_INVALID", "dump_start_indices содержит разные индексы сетки либо -1 (нет запроса)")
    forced = {i for i in choices if i >= 0}
    template = config.get("template")
    fields = {"policy", "delta_v_measure", "target_quaternion_wxyz", "pointing_tolerance_rad",
              "wheel_residual_limits_nms", "angular_rate_limit_rad_s", "dump_power_w", "stabilization_power_w"}
    if not isinstance(template, dict) or set(template) != fields:
        raise PlannerError("MOMENTUM_CONFIG_INVALID", "template должен содержать полный явный контракт dump_and_stabilize")
    initial = math.ceil(stabilization_after_dump(0., policy=template["policy"]) / quantum) * quantum
    dump_and_stabilize(name="validate", window=TimeWindow(name="validate", start_s=0., end_s=horizon),
        dump_duration_s=config["duration_grid_s"][0], stabilization_duration_s=initial, **template)
    return config, forced, initial


def mutable_intent(intent, window):
    """Удалить только свободные ранее созданные пары; frozen/past/outside сохраняются вместе."""
    result = intent.clone()
    fixed = {a["goal_id"] for a in intent.scenario.config.get("locked_actions", [])}
    if window:
        fixed.update(a.goal_id for a in window.preserved)
    if intent.initial_schedule:
        fixed.update(a.goal_id for a in intent.initial_schedule.actions
                     if a.locked or a.start_s < intent.scenario.config.get("past_until_s", 0.))
    removed = set()
    by_id = {goal.name: goal for goal in result.goals.get_items()}
    for goal in by_id.values():
        if goal.kind != "momentum_dump" or not goal.parameters.get("generated_momentum_dump"):
            continue
        pair = {goal.name, goal.parameters.get("stabilization_goal_id")}
        if not pair & fixed and (window is None or pair <= window.selected):
            removed.update(pair)
    result.goals = Goals(name=intent.goals.name)
    for goal in by_id.values():
        if goal.name not in removed:
            result.goals.add(goal.clone())
    result.scenario.config["constraints"] = [c for c in result.scenario.config.get("constraints", [])
        if not (c.get("generated_momentum_dump") and
                {c.get("expression", {}).get("before"), c.get("expression", {}).get("after")} & removed)]
    if result.initial_schedule:
        result.initial_schedule.actions = [a for a in result.initial_schedule.actions if a.goal_id not in removed]
    return result, removed


def local_window(window, bound, removed, added):
    """Добавить новые цели в переменную часть, сохраняя абсолютный prefix и suffix."""
    if window is None:
        return None
    from mission_planner.plugins.scheduler.window import PlanningWindow
    source = window.source.clone()
    source.scenario, source.goals = bound.scenario.clone(), bound.goals.clone()
    source.actions = [a for a in source.actions if a.goal_id not in removed]
    return PlanningWindow.prepare(source, window.start_s, window.end_s,
        goal_ids=sorted((window.selected - removed) | set(added)), quantum_s=window.quantum_s)


def plan_momentum(scheduler, intent, *, window=None, revalidate_block_configuration=False, calibration_choices_bound=False):
    """Первый полностью подтверждённый вариант: число разгрузок, затем порядок входных сеток.

    max_candidates ограничивает все вызовы GDS, включая начальный план и
    повторения с измеренными длительностями. Исчерпание сетки не доказывает
    глобальную недопустимость. Кандидат всегда исполняется с исходного состояния.
    """
    if not scheduler.physical_checks:
        raise PlannerError("MOMENTUM_PHYSICS_REQUIRED", "Автоматическая разгрузка требует L3")
    quantum = window.quantum_s if window else intent.scenario.time_quantum_s
    config, forced, initial = configuration(intent, quantum, window=window)
    base, removed = mutable_intent(intent, window)
    fixed_goals = {g.name for g in base.goals.get_items()
                   if g.kind == "momentum_dump" and g.parameters.get("generated_momentum_dump")}
    known_actions = ([*intent.initial_schedule.actions] if intent.initial_schedule else [])
    if window:
        known_actions.extend(window.preserved)
    fixed_starts = {a.start_s for a in known_actions if a.goal_id in fixed_goals}
    fixed_starts.update(a["start_s"] for a in base.scenario.config.get("locked_actions", []) if a["goal_id"] in fixed_goals)
    # Индекс списка не является физическим временем: после перестановки сетки
    # прошлый dump исполняет запрос только при совпадении настоящего start_s.
    fixed_indices = {i for i, start in enumerate(config["start_grid_s"]) if start in fixed_starts}
    available = [i for i, t in enumerate(config["start_grid_s"]) if i not in fixed_indices and
        (window.start_s if window else base.scenario.config.get("past_until_s", 0.)) <= t <
        (window.end_s if window else base.scenario.horizon_s) and abs(t / quantum - round(t / quantum)) <= 1e-8]
    # Будущие решения L1 остаются в исходной нумерации. Префикс не должен
    # ни исполнять их досрочно, ни объявлять ошибкой ещё не наступившее окно.
    pending = {i for i in forced if config["start_grid_s"][i] >= intent.scenario.horizon_s}
    requested = forced - fixed_indices - pending
    if len(requested) > config["max_dumps"]:
        raise PlannerError("MOMENTUM_DECISION_INVALID", "Запрошено больше новых разгрузок, чем max_dumps")
    if requested - set(available):
        raise PlannerError("MOMENTUM_DECISION_INVALID", "Запрошенный старт за пределами свободного окна или его сетки")
    durations = [d for d in config["duration_grid_s"] if abs(d / quantum - round(d / quantum)) <= 1e-8]
    attempts, last = [], None
    trigger = "outer_request" if requested else "wheel_saturation"

    def run(bound, added, indices, dump_durations, update):
        nonlocal last
        if len(attempts) >= config["max_candidates"]:
            return None
        entry = {"start_indices": list(indices), "dump_durations_s": list(dump_durations), "duration_update": update}
        attempts.append(entry)
        try:
            result = scheduler.plan(bound, window=local_window(window, bound, removed, added),
                revalidate_block_configuration=revalidate_block_configuration,
                _calibration_choices_bound=calibration_choices_bound, _momentum_choices_bound=True)
        except PlannerError as error:
            if error.code != "GOAL_WINDOW_EMPTY":
                raise
            entry.update(status="REJECTED", reason=error.code)
            return None
        entry.update(status=result.status, violations=sorted({v.code for v in result.violations}),
                     native_prefix_evaluations=result.diagnostics.get("native_prefix_evaluations", 0))
        last = result
        return result

    def finish(result, exhausted=False):
        result.diagnostics["momentum_search"] = {"trigger": trigger, "selection_order": config["selection_order"],
            "attempts": attempts, "candidate_budget": config["max_candidates"], "grid_exhausted": exhausted,
            "max_new_dumps": config["max_dumps"], "max_duration_updates": config["max_duration_updates"],
            "pending_start_indices": sorted(pending),
            "budget_exhausted": len(attempts) >= config["max_candidates"] and result.status != "FEASIBLE",
            "global_optimum_proven": False}
        return result

    if not requested:
        nominal = run(base, [], [], [], 0)
        if nominal is not None:
            if nominal.status == "FEASIBLE":
                trigger = "not_needed"
                return finish(nominal)
            codes = {v.code for v in nominal.violations} | set(nominal.diagnostics.get("physical_probe_violation_codes", []))
            if "WHEEL_SATURATION" not in codes:
                trigger = "no_wheel_saturation_evidence"
                return finish(nominal)
        elif len(attempts) < config["max_candidates"]:
            # Без физического свидетельства структурный отказ не оправдывает разгрузку.
            raise PlannerError("GOAL_WINDOW_EMPTY", "Исходная задача не имеет допустимого структурного окна")

    if available and not durations:
        raise PlannerError("MOMENTUM_CONFIG_INVALID", "Нет длительности разгрузки на сетке окна")
    upper = min(config["max_dumps"], len(available))
    for count in range(max(1, len(requested)), upper + 1):
        for indices in itertools.combinations(available, count):
            if not requested <= set(indices):
                continue
            for candidate_durations in itertools.product(durations, repeat=count):
                if len(attempts) >= config["max_candidates"]:
                    break
                bound, added = base.clone(), []
                for index, duration in zip(indices, candidate_durations):
                    start = config["start_grid_s"][index]
                    end = window.end_s if window else intent.scenario.horizon_s
                    name = f"auto-dump-at-{float(start)}s"
                    goals, constraints = dump_and_stabilize(name=name,
                        window=TimeWindow(name="recovery", start_s=start, end_s=end), dump_duration_s=duration,
                        stabilization_duration_s=initial, **config["template"])
                    goals.get(name + ":dump").windows = [TimeWindow(name="fixed-start", start_s=start, end_s=start+duration)]
                    goals.get(name + ":dump").parameters.update(
                        target_quaternion_wxyz=list(config["template"]["target_quaternion_wxyz"]),
                        pointing_tolerance_rad=config["template"]["pointing_tolerance_rad"], hold_before_dump=True)
                    for goal in goals.get_items():
                        if goal.name in {g.name for g in bound.goals.get_items()}:
                            raise PlannerError("CONTROL_ACTION_ID_CONFLICT", "Имя автоматической разгрузки уже занято")
                        goal.parameters.update(generated_momentum_dump=True, momentum_start_index=index)
                        bound.goals.add(goal); added.append(goal.name)
                    for constraint in constraints:
                        constraint.update(generated_momentum_dump=True, approval_state=config.get("approval_state", "draft"))
                    bound.scenario.config.setdefault("constraints", []).extend(constraints)
                for update in range(config["max_duration_updates"] + 1):
                    result = run(bound, added, indices, candidate_durations, update)
                    if result is None:
                        break
                    if result.status == "FEASIBLE":
                        return finish(result)
                    hints = result.diagnostics.get("physical_duration_hints", {})
                    feedback = result.diagnostics.get("dynamic_feedback")
                    measured = feedback.get("realized_durations", {}) if isinstance(feedback, dict) else getattr(feedback, "realized_durations", {})
                    # Предпочитаем фактический финальный rollout; prefix hints —
                    # лишь следующий кандидат, который ещё должен пройти полный L3.
                    changed = False
                    for name in added:
                        goal = bound.goals.get(name)
                        if goal.kind != "stabilize_after_dump":
                            continue
                        duration = measured.get(name, hints.get(name, goal.duration_s))
                        duration = math.ceil((duration - 1e-8) / quantum) * quantum
                        if duration > goal.duration_s + 1e-8:
                            goal.duration_s = duration; changed = True
                    if not changed:
                        break
                    bound.initial_schedule = result.clone()
            if len(attempts) >= config["max_candidates"]:
                break
        if len(attempts) >= config["max_candidates"]:
            break
    if last is None:
        last = ScheduleCandidate(name=f"plan-{intent.name}", scenario=base.scenario.clone(), goals=base.goals.clone())
    last.status, last.checked_hash = "TIMEOUT", None
    last.violations.append(Violation(name="momentum-search", code="MOMENTUM_SEARCH_EXHAUSTED",
        message="Не найден подтверждённый вариант в заданной сетке и бюджете разгрузок"))
    return finish(last, exhausted=len(attempts) < config["max_candidates"])
