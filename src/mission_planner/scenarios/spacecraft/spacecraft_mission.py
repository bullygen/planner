"""Spacecraft: перевод научного каталога и обзоров в общие MSB цели/блоки.

Здесь выбираются цели и задаются контракты. L2/GDS и L3/SOAP проверяют реальные
переходы; L4 в plugins/science/spacecraft/spacecraft.py считает выполненные экспозиции.
Аntennaarray и svlbi не импортируют этот каталог Single Dish.
"""

import math
from copy import deepcopy

from mission_planner.domain import (Action, BlockContract, DynamicConstraintFeedback, ExperimentIntent, Goals,
                                   ObservationGoal, PlanNode, TimeWindow, Violation)
from mission_planner.domain.hierarchy import configuration_hash, validate_node
from mission_planner.domain.plans import require_checked
from mission_planner.errors import PlannerError
from mission_planner.physics.astrometry.geometry import unit_direction
from mission_planner.physics.spacecraft.orientation import attitude_for_target
from mission_planner.physics.spacecraft.sky_field import POSITION_ANGLE_FRAME
from mission_planner.physics.spacecraft.sky_field import field_axis_body
from mission_planner.plugins.twin.spacecraft.spacecraft_instrument import InstrumentAdapter
from mission_planner.plugins.twin.spacecraft.spacecraft_instrument import pointing_reference


def observation_goal(source, *, duration_s, windows, contract, orientation,
                     time_quantum_s=60., optional=False, survey_id=None, sandbox=False):
    """Связать координаты ICRF, прибор, физические параметры и научные компоненты.

Не генерирует траекторию сканирования или источник питания. Их задаёт контракт.
scientific_value, priority, urgency независимы; partial science явно разрешается.
"""
    mode = source["mode"]
    if mode not in {"point", "scan_bkna", "scan_spacecraft", "spectral_survey", "calibration"}:
        raise PlannerError("OBSERVATION_MODE_UNKNOWN", "Неизвестный режим Single Dish", mode=mode)
    if source.get("frame") != "ICRF" or not source.get("enabled", True):
        raise PlannerError("SOURCE_INVALID", "Нужен включённый источник в ICRF")
    ra, dec = source["ra_rad"], source["dec_rad"]
    if not 0 <= ra < 2 * math.pi or not -math.pi / 2 <= dec <= math.pi / 2:
        raise PlannerError("SOURCE_INVALID", "Координаты должны быть в радианах ICRF")
    if (not 0 < time_quantum_s < math.inf or not 0 < duration_s < math.inf
            or not math.isclose(duration_s / time_quantum_s, round(duration_s / time_quantum_s), abs_tol=1e-8, rel_tol=0)
            or not windows or not any(w.end_s - w.start_s >= duration_s for w in windows)):
        raise PlannerError("OBSERVATION_INTERVAL_INVALID", "Длительность должна лежать на сетке и помещаться в окно")
    if type(sandbox) is not bool:
        raise PlannerError('OBSERVATION_CONTRACT_INVALID', 'sandbox должен быть boolean')
    if mode == "point" and not 1200 <= duration_s <= 3600 and not (sandbox and 2 <= duration_s < 1200):
        raise PlannerError("POINT_DURATION_INVALID", "Для point нужно от 20 до 60 min")
    if mode == "spectral_survey" and not survey_id:
        raise PlannerError("SURVEY_BLOCK_REQUIRED", "Точка обзора должна принадлежать SpectralSurveyBlock")
    try:
        instrument = deepcopy(contract["instrument"])
        resources = instrument["exclusive_resources"]
        power = instrument["additional_power_w"]
        if (not instrument["name"] or not instrument["provenance"] or not resources
                or not isinstance(resources, list) or any(not isinstance(r, str) or not r for r in resources)
                or not 0 <= power < math.inf or len(resources) != len(set(resources))):
            raise ValueError("instrument")
        quaternion = attitude_for_target(unit_direction(ra, dec), orientation["telescope_axis_body"],
                                         orientation["reference_axis_body"], contract["roll_rad"])
        params = {"instrument": instrument, "additional_power_w": power,
                  "target_quaternion_wxyz": quaternion, "pointing_tolerance_rad": contract["pointing_tolerance_rad"],
                  "soap": {"kind": "stop"}, "produces_observations": mode != "calibration",
                  "requires_pointing": True,
                  "partial_science_allowed": contract["partial_science_allowed"],
                  "low_priority_too": source.get("low_priority_too", False),
                  "scientific_value": source["scientific_value"], "urgency": source["urgency"],
                  "bands": deepcopy(instrument["bands"]), "recording_streams": deepcopy(instrument["recording_streams"])}
        if not isinstance(params["partial_science_allowed"], bool) or not math.isfinite(contract["roll_rad"]):
            raise ValueError("science or roll")
        if any(not 0 <= source[k] < math.inf for k in ("priority", "scientific_value", "urgency")):
            raise ValueError("science values")
        if mode == "scan_bkna":
            params["instrument_contract"] = deepcopy(contract["instrument_contract"])
            scan = params["instrument_contract"]["scan"]
            if scan.get("position_angle_frame", POSITION_ANGLE_FRAME) != POSITION_ANGLE_FRAME:
                raise ValueError("position angle frame")
            scan.update(position_angle_frame=POSITION_ANGLE_FRAME, center_icrf_rad=[ra, dec],
                        field_axis_body=field_axis_body([ra, dec], scan["position_angle_rad"], quaternion))
        elif mode == "scan_spacecraft":
            params.update(soap={"kind": "scan", "velocity_rad_s": deepcopy(contract["velocity_rad_s"])},
                          attitude_trajectory=deepcopy(contract["attitude_trajectory"]),
                          max_angular_rate_rad_s=deepcopy(contract["max_angular_rate_rad_s"]))
        from mission_planner.scenarios.spacecraft.spacecraft_predicates import predicate_groups
        params['predicates'] = predicate_groups(contract.get('predicates', {}))
        for flag in ('flag_is_slew_needed',):
            if flag in contract:
                if type(contract[flag]) is not bool:
                    raise ValueError(flag)
                params[flag] = contract[flag]
        if 'memory' in contract:
            memory = contract['memory']
            if (not isinstance(memory, dict) or set(memory) - {'storage_policy', 'estimated_bytes'}
                    or memory.get('storage_policy') is not None and not isinstance(memory['storage_policy'], str)
                    or memory.get('estimated_bytes') is not None and
                        (type(memory['estimated_bytes']) is not int or memory['estimated_bytes'] < 0)):
                raise ValueError('memory')
            params['memory'] = deepcopy(memory)
        if 'object_history_ref' in contract:
            if contract['object_history_ref'] is not None and not isinstance(contract['object_history_ref'], str):
                raise ValueError('object_history_ref')
            params['object_history_ref'] = contract['object_history_ref']
        if survey_id:
            params["survey_id"] = survey_id
        if "flag_is_calibration_needed" in contract:
            if not isinstance(contract["flag_is_calibration_needed"], bool):
                raise ValueError("calibration flag")
            params["flag_is_calibration_needed"] = contract["flag_is_calibration_needed"]
            if contract["flag_is_calibration_needed"]:
                params["calibration_request"] = deepcopy(contract["calibration_request"])
    except (KeyError, TypeError, ValueError) as exc:
        raise PlannerError("OBSERVATION_CONTRACT_INVALID", "Заполните контракт прибора, ориентации и научных требований") from exc
    from mission_planner.scenarios.spacecraft.spacecraft_catalogue_identity import goal_catalogue_provenance
    goal = ObservationGoal(name=f"observe-{source['source_id']}", target_id=source["source_id"], kind=mode,
                           duration_s=float(duration_s), windows=[w.clone() for w in windows],
                           resources=list(dict.fromkeys(["spacecraft", *resources])), priority=source["priority"],
                           optional=optional, parameters=params, provenance=goal_catalogue_provenance(source))
    pointing_reference(params, duration_s)
    InstrumentAdapter.validate(Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=mode,
                                      start_s=0., duration_s=duration_s, resources=goal.resources, parameters=params))
    return goal


def spectral_survey_intent(scenario, sources, *, name, start_s, end_s, contracts, orientation):
    """Несколько десятков точек, каждая со своей экспозицией, в одном окне 4–8 h.

Времена абсолютны относительно scenario.epoch_utc. Эпоха/исходное состояние
не сдвигаются. Для mission schedule добавьте цели и используйте local repair;
этот самостоятельный intent нужен для отдельного расчёта всего обзора.
"""
    if scenario.scenario != "spacecraft" or not 14400 <= end_s - start_s <= 28800 or not 0 <= start_s < end_s <= scenario.horizon_s:
        raise PlannerError("SURVEY_WINDOW_INVALID", "Обзору нужно непрерывное окно от 4 до 8 h внутри миссии")
    if len(sources) < 20 or len({s["source_id"] for s in sources}) != len(sources):
        raise PlannerError("SURVEY_POINTS_INVALID", "Нужно хотя бы 20 различных точек обзора")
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
    if not 14400 <= end_s - start_s <= 28800:
        raise PlannerError("SURVEY_WINDOW_INVALID", "Обзору нужно окно от 4 до 8 h")
    goals = [g for g in schedule.goals.get_items() if g.parameters.get("survey_id") == survey_id]
    ids = {g.name for g in goals}
    points = [a for a in schedule.actions if a.goal_id in ids]
    if len(goals) < 20 or len(points) != len(goals):
        raise PlannerError("SURVEY_INCOMPLETE", "В блок входят все запрошенные точки обзора")
    chains = {goal.name: {goal.name, *(g.name for g in schedule.goals.get_items()
              if g.kind == "calibration" and g.parameters.get("calibrates_goal_id") == goal.name)} for goal in goals}
    chain_ids = set().union(*chains.values())
    selected = [a for a in schedule.actions if a.goal_id in chain_ids or a.parameters.get("transition_to") in chain_ids
                or a.parameters.get("hold_for") in chain_ids]
    if any(a.start_s < start_s or a.get_end_s() > end_s for a in selected):
        raise PlannerError("SURVEY_WINDOW_INVALID", "Переход к первой точке и все наблюдения должны входить в окно")
    actual_end = max(a.get_end_s() for a in selected)
    if not 14400 <= actual_end - start_s <= 28800:
        raise PlannerError("SURVEY_DURATION_INVALID", "Исполненные точки и переходы не образуют обзор длительностью 4–8 h")
    selected_names = {a.name for a in selected}
    if any(a.name not in selected_names and a.start_s < actual_end and a.get_end_s() > start_s for a in schedule.actions):
        raise PlannerError("SURVEY_INTERRUPTED", "Внутри цельного обзора размещено постороннее действие")
    children = []
    for point in sorted(points, key=lambda a: a.start_s):
        related = [a.clone() for a in selected if a.goal_id in chains[point.goal_id]
                   or a.parameters.get("transition_to") in chains[point.goal_id]
                   or a.parameters.get("hold_for") in chains[point.goal_id]]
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
initial_starts_s — необязательный список начальных приближений, по одному
словарю {goal_id: absolute_start_s} на рестарт. Это предпочтения, не hard окна.
"""
    from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler

    if isinstance(restarts, bool) or not isinstance(restarts, int) or not 1 <= restarts <= 100:
        raise PlannerError("SURVEY_SEARCH_BUDGET", "Нужно от 1 до 100 явных рестартов")
    if schedule.scenario.scenario != "spacecraft" or survey.scenario.scenario != "spacecraft":
        raise PlannerError("SURVEY_SCENARIO_INVALID", "Спектральный обзор относится к spacecraft")
    if schedule.scenario.to_dict() != survey.scenario.to_dict():
        raise PlannerError("SURVEY_CONTEXT_MISMATCH", "Обзор и миссия должны иметь одну эпоху, горизонт и конфигурацию")
    new_goals = survey.goals.get_items()
    ids = {g.name for g in new_goals}
    if ids & {g.name for g in schedule.goals.get_items()} or len(new_goals) < 20:
        raise PlannerError("SURVEY_POINTS_INVALID", "Нужны новые цели обзора без конфликтов ID")
    windows = {(w.start_s, w.end_s) for g in new_goals for w in g.windows}
    survey_ids = {g.parameters.get("survey_id") for g in new_goals}
    if (len(windows) != 1 or len(survey_ids) != 1 or not all(isinstance(value, str) and value for value in survey_ids)
            or any(g.kind != "spectral_survey" or g.optional for g in new_goals)):
        raise PlannerError("SURVEY_POINTS_INVALID", "Все точки обязательны и принадлежат одному окну обзора")
    survey_id = next(iter(survey_ids))
    start, end = next(iter(windows))
    initializations = ([survey.decisions.get("preferred_starts_s", {})] * restarts
                       if initial_starts_s is None else initial_starts_s)
    if not isinstance(initializations, list) or len(initializations) != restarts:
        raise PlannerError("SURVEY_INITIALIZATION_INVALID", "Нужно одно начальное приближение на рестарт")
    durations = {goal.name: goal.duration_s for goal in new_goals}
    for initial in initializations:
        if (not isinstance(initial, dict) or set(initial) - ids
                or any(type(value) not in (int, float) or not math.isfinite(value)
                       or not start <= value <= end - durations[key] for key, value in initial.items())):
            raise PlannerError("SURVEY_INITIALIZATION_INVALID", "Начальные старты должны относиться к точкам обзора и лежать в его окне")
    trials, best, best_cost = [], None, math.inf
    for index in range(restarts):
        if control:
            control()
        candidate = schedule.clone()
        candidate.scenario.seed = survey.seed + index
        for goal in new_goals:
            candidate.goals.add(goal.clone())
            # Явное начальное приближение L1/пользователя; его времена не
            # считаются допустимыми до repair. Без него GDS сам ищет размещение.
            preferred = initializations[index].get(goal.name)
            if preferred is not None:
                candidate.actions.append(Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id,
                    kind=goal.kind, start_s=preferred, duration_s=goal.duration_s,
                    resources=goal.resources, parameters=deepcopy(goal.parameters)))
        result = GdsScheduler(spacecraft_twin=spacecraft_twin).repair(candidate,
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
                       "initial_starts_s": deepcopy(initializations[index]),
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
