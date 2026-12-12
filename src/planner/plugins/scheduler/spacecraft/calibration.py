"""L2 spacecraft: назначение калибраторов с полными GDS/L3 проверками.

Контракт данных находится в spacecraft_calibration. Антенная сеть
и периодические КРСДБ batch используют свои правила и не зависят от модуля.
"""

import itertools
import math

from planner.domain import ScheduleCandidate, Violation
from planner.errors import PlannerError
from planner.plugins.scheduler.spacecraft.spacecraft_calibration import calibration_options


def calibration_targets(intent, window=None):
    """Свободные пары пересматриваются вместе; locked/past пары сохраняются целиком."""
    locked = {a["goal_id"] for a in intent.scenario.config.get("locked_actions", [])}
    omitted = set(intent.decisions.get("omit_goal_ids", []))
    targets = []
    goals = intent.goals.get_all()
    for goal in goals.values():
        if not goal.parameters.get("flag_is_calibration_needed") or goal.name in omitted:
            continue
        cal_id = goal.parameters.get("calibration_goal_id")
        if cal_id is not None:
            old = goals.get(cal_id) if isinstance(cal_id, str) else None
            if old is None or old.kind != "calibration" or old.parameters.get("calibrates_goal_id") != goal.name:
                raise PlannerError("CALIBRATION_ID_CONFLICT", "Укажите существующую калибровку этого наблюдения")
        if window and goal.name not in window.selected:
            if not cal_id:
                raise PlannerError("CALIBRATION_OUTSIDE_WINDOW", "Включите цель без калибровки в окно поиска")
            continue
        if window and cal_id and cal_id not in window.selected:
            # Отдельная ручная правка science не меняет сохранённую калибровку.
            # Для нового выбора источника пользователь выбирает оба члена пары.
            continue
        if goal.name in locked or cal_id in locked:
            continue
        targets.append(goal)
    return targets


def plan_calibrations(scheduler, intent, *, window=None, revalidate_block_configuration=False, targets=None):
    """Перебрать назначения в явном бюджете; вернуть лучший подтверждённый вариант.

    Пользователь явно выбирает порядок: omitted_priority, затем фактические slew_s.
    Это политика выбора вариантов L2, не новая научная/физическая метрика.
    Полнота перебора не доказывает глобальный optimum временного поиска GDS.
    """
    from planner.plugins.scheduler.checker import check_schedule

    config = intent.scenario.config.get("calibration", {})
    if config.get("selection_order") != ["omitted_priority", "slew_s"]:
        raise PlannerError("CALIBRATION_SELECTION_REQUIRED", "Задайте selection_order: omitted_priority, slew_s")
    budget = config.get("max_combinations", 32)
    if type(budget) is not int or not 1 <= budget <= 10000:
        raise PlannerError("COMPUTE_BUDGET", "max_combinations должен лежать в [1,10000]")
    forced_omit = set(intent.decisions.get("omit_goal_ids", []))
    if targets is None:
        targets = calibration_targets(intent, window)
    by_id = intent.goals.get_all()
    old_ids = {g.parameters["calibration_goal_id"] for g in targets if g.parameters.get("calibration_goal_id")}
    choices, exclusions = [], {}
    for goal in targets:
        options, exclusions[goal.name] = calibration_options(intent.scenario, goal)
        choices.append([*options, *([None] if goal.optional else [])])
    total = math.prod(len(options) for options in choices)
    attempts, best, best_key = [], None, None
    for combination in itertools.islice(itertools.product(*choices), budget):
        bound = intent.clone()
        for key in old_ids:
            bound.goals.remove(key)
        omitted = set(forced_omit)
        new_ids, selected = [], {}
        for original, option in zip(targets, combination):
            goal = bound.goals.get(original.name)
            if option is None:
                omitted.add(goal.name)
                old_id = goal.parameters.get("calibration_goal_id")
                if old_id in old_ids:
                    bound.goals.add(by_id[old_id])
                    bound.goals.get(old_id).optional = True
                    omitted.add(old_id)
                    new_ids.append(old_id)
                selected[goal.name] = None
                continue
            cal = option["goal"]
            if bound.goals.has_item(cal.name):
                raise PlannerError("CALIBRATION_ID_CONFLICT", "Имя калибровочного действия уже используется")
            # Нужная optional science и её calibration включаются/исключаются вместе.
            goal.optional = False
            goal.parameters["calibration_goal_id"] = cal.name
            bound.goals.add(cal); new_ids.append(cal.name)
            source = option["source"]
            existing = next((s for s in bound.scenario.config["sources"] if s["source_id"] == source["source_id"]), None)
            if existing is not None and any(existing.get(k) != source[k] for k in ("frame", "ra_rad", "dec_rad")):
                raise PlannerError("CALIBRATION_SOURCE_CONFLICT", "Координаты ID калибратора расходятся с каталогом сценария")
            selected[goal.name] = source["source_id"]
        bound.decisions["omit_goal_ids"] = sorted(omitted)
        local = window.for_candidate(bound, added=new_ids) if window else None
        try:
            result = scheduler.plan(bound, window=local, revalidate_block_configuration=revalidate_block_configuration,
                                    _calibration_choices_bound=True)
        except PlannerError as error:
            if error.code not in {"0478_GOAL_WINDOW_EMPTY"}:
                raise
            attempts.append({"selected": selected, "status": "REJECTED", "reason": error.code})
            continue
        # Вернуть исходную optional семантику для L4 и следующих manual repair.
        # Временное исключение пары при неудаче калибровки — результат этого
        # перебора, а не новый постоянный запрет L1. Явные запреты пользователя
        # при этом сохраняются, как и остальные decision variables.
        if "omit_goal_ids" in intent.decisions:
            result.repaired_decisions["omit_goal_ids"] = list(intent.decisions["omit_goal_ids"])
        else:
            result.repaired_decisions.pop("omit_goal_ids", None)
        for original in targets:
            goal = result.goals.get(original.name)
            goal.optional = original.optional
            cal_id = goal.parameters.get("calibration_goal_id")
            if cal_id:
                result.goals.get(cal_id).optional = original.optional
        if result.status == "FEASIBLE":
            # Изменена только optional метка, динамика та же; structural hash обновляется
            # без повторного запуска SOAP. Полный trace физического pass сохраняется.
            checked = check_schedule(result)
            if checked.status != "FEASIBLE":
                result = checked
            else:
                result.checked_hash = checked.checked_hash
        included = {a.goal_id for a in result.actions}
        omitted_priority = sum(g.priority for g in by_id.values() if g.name not in old_ids and g.name not in included and g.optional)
        slew = sum(a.duration_s for a in result.actions if a.parameters.get("soap", {}).get("kind") == "slew")
        attempts.append({"selected": selected, "status": result.status, "omitted_priority": omitted_priority,
                         "slew_s": slew, "violations": [v.code for v in result.violations]})
        key = (omitted_priority, slew)
        if result.status == "FEASIBLE" and (best is None or key < best_key):
            best, best_key = result, key
    receipt = {"combinations": total, "attempts": attempts, "excluded": exclusions,
               "searched_all_assignments": len(attempts) == total,
               "global_optimum_proven": False, "selection_order": config["selection_order"]}
    if best is None:
        best = ScheduleCandidate(name=f"calibration-{intent.name}", scenario=intent.scenario.clone(), goals=intent.goals.clone(),
            blocks=[b.clone() for b in intent.blocks], actions=[a.clone() for a in window.preserved] if window else [],
            status="TIMEOUT" if len(attempts) < total else "INFEASIBLE", violations=[Violation(name="calibration-search",
                code="0192_CALIBRATION_SEARCH_UNCONFIRMED", message="Поиск не дал подтверждённой калибровочной цепочки")])
    best.diagnostics["calibration_selection"] = receipt
    return best
