"""Spacecraft: перевод научного каталога и обзоров в общие MSB цели/блоки.

Здесь выбираются цели и задаются контракты. L2/GDS и L3/SOAP проверяют реальные
переходы; L4 в plugins/science/spacecraft/spacecraft.py считает выполненные экспозиции.
Аntennaarray и svlbi не импортируют этот каталог Single Dish.
"""

import math

from planner.domain import (BlockContract, DynamicConstraintFeedback, ExperimentIntent, Goals,
                            PlanNode, TimeWindow, Violation)
from planner.domain.hierarchy import configuration_hash, validate_node
from planner.domain.plans import require_checked
from planner.errors import PlannerError
from planner.plugins.experiment.spacecraft.observation_goal import observation_goal


def spectral_survey_intent(scenario, sources, *, name, start_s, end_s, contracts, orientation):
    """Выбранные пользователем точки с индивидуальными экспозициями в заданном окне.

Времена абсолютны относительно scenario.epoch_utc. Эпоха/исходное состояние
не сдвигаются. Для mission schedule добавьте цели и используйте local repair;
этот самостоятельный intent нужен для отдельного расчёта всего обзора.
"""
    if scenario.scenario != "spacecraft" or not 0 <= start_s < end_s <= scenario.horizon_s:
        raise PlannerError("SURVEY_WINDOW_INVALID", "Окно должно находиться внутри горизонта модели")
    if not sources or len({s["source_id"] for s in sources}) != len(sources):
        raise PlannerError("SURVEY_POINTS_INVALID", "Выберите различные точки обзора")
    catalogue = {s["source_id"]: s for s in scenario.config["sources"]}
    goals = Goals(name=f"{name}-points")
    window = TimeWindow(name=name, start_s=start_s, end_s=end_s)
    for source in sources:
        if source["mode"] != "spectral_survey" or catalogue.get(source["source_id"]) != source:
            raise PlannerError("SURVEY_POINTS_INVALID", "Точки обзора должны совпадать с candidates в каталоге сценария")
        contract = contracts.get(source["source_id"])
        if contract is None or "required_exposure_s" not in contract:
            raise PlannerError("OBSERVATION_CONTRACT_MISSING", "Задайте экспозицию и контракт каждой точки обзора")
        goals.add(observation_goal(source, duration_s=contract["required_exposure_s"], windows=[window],
                                   contract=contract, orientation=orientation, time_quantum_s=scenario.time_quantum_s,
                                   survey_id=name))
    if sum(g.duration_s for g in goals.get_items()) > end_s - start_s:
        raise PlannerError("SURVEY_EXPOSURE_OVERFLOW", "Сумма экспозиций превышает окно ещё до расчёта переходов")
    return ExperimentIntent(name=name, scenario=scenario.clone(), goals=goals, seed=scenario.seed)


def spectral_survey_block(schedule, survey_id, *, start_s, end_s):
    """Сохранить подтверждённые точки/переходы как перемещаемый целиком блок.

EXPANDABLE защищает внутренности текущей версии; expand_block разрешён явно
для нового поиска порядка. Перенос инвалидирует старый rollout и требует L3.
"""
    require_checked(schedule)
    if schedule.scenario.scenario != "spacecraft" or schedule.diagnostics.get("check_level") != "dynamics":
        raise PlannerError("SURVEY_L3_REQUIRED", "Блок обзора требует динамической проверки расписания")
    if not 0 <= start_s < end_s <= schedule.scenario.horizon_s:
        raise PlannerError("SURVEY_WINDOW_INVALID", "Окно должно находиться внутри горизонта модели")
    goals = schedule.goals.get_items()
    ids = {g.name for g in goals if g.parameters.get("survey_id") == survey_id}
    points = [a for a in schedule.actions if a.goal_id in ids]
    if not ids or len(points) != len(ids):
        raise PlannerError("SURVEY_INCOMPLETE", "В блок входят все запрошенные точки обзора")
    owners = {key: {key} for key in ids}
    for goal in goals:
        target = goal.parameters.get("calibrates_goal_id")
        if goal.kind == "calibration" and target in ids:
            owners.setdefault(goal.name, set()).add(target)
    by_point = {key: [] for key in ids}
    selected = []
    for action in schedule.actions:
        links = (action.goal_id, action.parameters.get("transition_to"), action.parameters.get("hold_for"))
        matching = {point for key in links for point in owners.get(key, ())}
        if matching:
            selected.append(action)
            for key in matching:
                by_point[key].append(action)
    if any(a.start_s < start_s or a.get_end_s() > end_s for a in selected):
        raise PlannerError("SURVEY_WINDOW_INVALID", "Переход к первой точке и все наблюдения должны входить в окно")
    actual_end = max(a.get_end_s() for a in selected)
    selected_names = {a.name for a in selected}
    if any(a.name not in selected_names and a.start_s < actual_end and a.get_end_s() > start_s for a in schedule.actions):
        raise PlannerError("SURVEY_INTERRUPTED", "Внутри цельного обзора размещено постороннее действие")
    children = []
    for point in sorted(points, key=lambda a: a.start_s):
        related = [a.clone() for a in by_point[point.goal_id]]
        origin = min(a.start_s for a in related)
        local_goals = Goals(name=f"{point.goal_id}-goals")
        for action in related:
            action.start_s -= origin
            action.block_id = survey_id
            local_goals.add(schedule.goals.get(action.goal_id).clone())
        children.append(PlanNode(name=point.goal_id, level="routine", offset_s=origin - start_s,
                                 actions=related, goals=local_goals))
    node = PlanNode(name=survey_id, level="block", mode="EXPANDABLE", expansion_allowed=True,
                    children=children, contract=BlockContract(name=f"{survey_id}-contract",
                        duration={"nominal": actual_end - start_s},
                        validated_config_hashes=[configuration_hash(schedule.scenario)],
                        science_contract={"mode": "spectral_survey", "points": len(points), "completion": "completed_points"}))
    node.provenance = {"parent_schedule": schedule.name, "checked_hash": schedule.checked_hash,
                       "window_s": [start_s, actual_end], "check_level": "dynamics",
                       "slew_duration_s": sum(a.duration_s for a in selected if a.parameters.get("soap", {}).get("kind") == "slew")}
    validate_node(node)
    return node


def plan_spectral_survey(schedule, survey, *, restarts=3, spacecraft_twin=None, initial_starts_s=None,
                         control=None, progress=None):
    """Локальный GDS multistart; выбрать наименьший SOAP-подтверждённый slew.

schedule содержит существующую миссию; survey задаёт новые цели и общее окно.
В каждый prefix входят все предшествующие действия. Изменение порядка точек
испытывается native callbacks, не оценивается угловым расстоянием. Возвращает
лучшую найденную версию и receipt всех рестартов, без обещания global optimum.
Архивный аргумент initial_starts_s читается для совместимости. Каждая
попытка ищет времена новых целей на основе их окон и физических условий.
"""
    from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler

    if type(restarts) is not int or restarts < 1:
        raise PlannerError("SURVEY_SEARCH_BUDGET", "Нужно положительное число явных рестартов")
    if schedule.scenario.scenario != "spacecraft" or survey.scenario.scenario != "spacecraft":
        raise PlannerError("SURVEY_SCENARIO_INVALID", "Спектральный обзор относится к spacecraft")
    if schedule.scenario.to_dict() != survey.scenario.to_dict():
        raise PlannerError("SURVEY_CONTEXT_MISMATCH", "Обзор и миссия должны иметь одну эпоху, горизонт и конфигурацию")
    new_goals = survey.goals.get_items()
    ids = {g.name for g in new_goals}
    if ids & {g.name for g in schedule.goals.get_items()} or not new_goals:
        raise PlannerError("SURVEY_POINTS_INVALID", "Нужны новые цели обзора без конфликтов ID")
    windows = {(w.start_s, w.end_s) for g in new_goals for w in g.windows}
    survey_ids = {g.parameters.get("survey_id") for g in new_goals}
    if (len(windows) != 1 or len(survey_ids) != 1 or not all(isinstance(value, str) and value for value in survey_ids)
            or any(g.kind != "spectral_survey" or g.optional for g in new_goals)):
        raise PlannerError("SURVEY_POINTS_INVALID", "Все точки обязательны и принадлежат одному окну обзора")
    survey_id = next(iter(survey_ids))
    start, end = next(iter(windows))
    trials, best, best_cost = [], None, math.inf
    for index in range(restarts):
        if control:
            control()
        if index == 0:
            scheduler = GdsScheduler(spacecraft_twin=spacecraft_twin)
        candidate = schedule.clone()
        candidate.scenario.seed = survey.seed + index
        for goal in new_goals:
            candidate.goals.add(goal.clone())
        result = scheduler.repair(candidate,
            DynamicConstraintFeedback(name="survey-search"), window_s=[start, end], goal_ids=sorted(ids))
        cost = None
        if result.status == "FEASIBLE":
            try:
                validated_block = spectral_survey_block(result, survey_id, start_s=start, end_s=end)
            except PlannerError as error:
                result.status, result.checked_hash = "INFEASIBLE", None
                result.violations.append(Violation(name="survey-contract", code=error.code, message=error.message,
                                                   activity_ids=[a.name for a in result.actions if a.goal_id in ids]))
        if result.status == "FEASIBLE":
            # Весь подтверждённый блок: переходы к точкам И их калибровкам.
            # Стоимость не должна выбирать дешёвые science slews с дорогой поддержкой.
            cost = validated_block.provenance["slew_duration_s"]
            if cost < best_cost:
                best, best_cost = result, cost
        trials.append({"seed": candidate.scenario.seed, "status": result.status, "slew_duration_s": cost,
                       "point_order": [a.goal_id for a in sorted(result.actions, key=lambda a: a.start_s) if a.goal_id in ids],
                       "violations": [v.to_dict() for v in result.violations]})
        if progress:
            progress({"stage": "survey", "completed_restarts": index + 1, "total_restarts": restarts,
                      "status": result.status, "slew_duration_s": cost})
    if best is None:
        raise PlannerError("SURVEY_SEARCH_UNCONFIRMED", "Ни один рестарт не дал подтверждённого обзора", trials=trials)
    best.diagnostics["survey_search"] = {"method": "gds_multistart_native_transition_grid", "trials": trials,
                                         "survey_id": survey_id,
                                         "selected_slew_duration_s": best_cost, "global_optimum_proven": False}
    return best
