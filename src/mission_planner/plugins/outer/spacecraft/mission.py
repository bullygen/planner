"""L1 spacecraft: целочисленное назначение целей на окна года/кампаний.

SciPy/HiGHS решает явную модель assignment + capacity. Длительности экспозиций
дают необходимые ограничения; переходы, геометрию, ресурсы и реальную науку
проверяют L2–L4. Antennaarray не использует этот каталог и календарь миссии.
"""

import math
from copy import deepcopy

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from mission_planner.domain import MissionAllocation
from mission_planner.domain.mission import allocation_hash
from mission_planner.domain.hierarchy import flatten_node
from mission_planner.errors import PlannerError
from mission_planner.scenarios.spacecraft.spacecraft import validate_mission_events
from mission_planner.storage.local_project_store import digest


def validate_calendar(intent, windows):
    """Фиксированные внешние сеансы резервируют всё окно, включая внутренние gaps."""
    if intent.scenario.scenario != "spacecraft" or intent.initial_schedule is not None:
        raise PlannerError("MISSION_INPUT_INVALID", "Нужен spacecraft intent; начальные старты задайте в decisions")
    scenario = intent.scenario
    validate_mission_events(scenario.config, horizon_s=scenario.horizon_s)
    sessions = scenario.config.get("fixed_svlbi_sessions", [])
    ids, previous_end = set(), 0.
    for window in sorted(windows, key=lambda w: w["start_s"]):
        try:
            start, end, quantum = (window[k] for k in ("start_s", "end_s", "quantum_s"))
            if (not all(math.isfinite(x) for x in (start, end, quantum))
                    or not previous_end <= start < end <= scenario.horizon_s
                    or not scenario.time_quantum_s <= quantum
                    or any(abs(x - round(x)) > 1e-8 for x in (start / quantum, end / quantum, quantum / scenario.time_quantum_s))
                    or not window["window_id"] or window["window_id"] in ids
                    or not window["campaign_id"] or not str(window["mission_year"])
                    or not isinstance(window["allowed_modes"], list) or not window["allowed_modes"]):
                raise ValueError("calendar")
            if any(start < s["end_s"] and s["start_s"] < end for s in sessions):
                raise PlannerError("MISSION_CALENDAR_OVERLAP", "Окно науки пересекает fixed КРСДБ сеанс", window_id=window["window_id"])
            ids.add(window["window_id"]); previous_end = end
        except (KeyError, TypeError, ValueError) as exc:
            raise PlannerError("MISSION_CALENDAR_INVALID", "Нужны непересекающиеся окна с годом, кампанией, режимами и шагом сетки") from exc
    if not windows:
        raise PlannerError("MISSION_CALENDAR_INVALID", "Задайте хотя бы одно окно кампании")
    if not scenario.sandbox:
        years = {str(w["mission_year"]) for w in windows}
        if any(not 2 <= sum(str(s["mission_year"]) == year for s in sessions) <= 5 for year in years):
            raise PlannerError("FIXED_SESSION_INVALID", "Для каждого года production программы нужны 2–5 согласованных сеансов")
    result = sorted(deepcopy(windows), key=lambda w: w["start_s"])
    from astropy.time import TimeDelta
    from mission_planner.physics.astrometry.time import utc_time
    epoch = utc_time(scenario.epoch_utc)
    for window in result:
        for boundary in ("start", "end"):
            window[f"{boundary}_utc"] = (epoch + TimeDelta(window[f"{boundary}_s"], format="sec")).utc.isot + "Z"
    return result


def _tasks(intent, groups):
    """Группы неделимы при назначении; сохранённые блоки исключены из переменных."""
    goals = {g.name: g for g in intent.goals.get_items()}
    fixed = {p.goal_map[a.goal_id] for p in intent.blocks for a in flatten_node(p.node)}
    if fixed - goals.keys():
        raise PlannerError("MISSION_FIXED_GOAL_MISSING", "Цели сохранённых блоков должны присутствовать в программе")
    used, ids, tasks = set(fixed), set(), []
    for group in groups:
        members = group["goal_ids"]
        span = group["minimum_span_s"]
        if (not group["group_id"] or group["group_id"] in ids or not members or len(set(members)) != len(members)
                or set(members) - goals.keys() or set(members) & used or not 0 <= span < math.inf):
            raise PlannerError("MISSION_GROUP_INVALID", "Группы требуют уникальные ID, непересекающиеся цели и конечный minimum_span_s")
        rows = [goals[g] for g in members]
        if any(g.kind == "spectral_survey" for g in rows):
            group.setdefault("maximum_span_s", 28800.)
            if sum(g.kind == "spectral_survey" for g in rows) < 20 or not 14400. <= span <= group["maximum_span_s"] <= 28800.:
                raise PlannerError("SURVEY_GROUP_INVALID", "Обзор требует минимум 20 точек и границы длительности 4–8 h")
        if "maximum_span_s" in group and not span <= group["maximum_span_s"] < math.inf:
            raise PlannerError("MISSION_GROUP_INVALID", "maximum_span_s должен быть конечным и не меньше minimum_span_s")
        tasks.append((group["group_id"], rows, max(span, sum(g.duration_s for g in rows))))
        used.update(members); ids.add(group["group_id"])
    if any(g.kind == "spectral_survey" and g.name not in used for g in goals.values()):
        raise PlannerError("SURVEY_BLOCK_REQUIRED", "Точки спектрального обзора назначаются только целой группой")
    tasks.extend((g.name, [g], g.duration_s) for g in goals.values() if g.name not in used)
    if len({t[0] for t in tasks}) != len(tasks):
        raise PlannerError("MISSION_GROUP_INVALID", "ID группы конфликтует с ID самостоятельной цели")
    if any("spacecraft" not in g.resources for _, rows, _ in tasks for g in rows):
        raise PlannerError("MISSION_RESOURCE_CONTRACT", "Этот календарь распределяет последовательные действия с ресурсом spacecraft")
    return tasks, fixed


def _compatible(goals, duration, window, horizon):
    """Только точные границы/режимы; углы не превращаются в оценку slew."""
    quantum = window["quantum_s"]
    if math.ceil(duration / quantum) > round((window["end_s"] - window["start_s"]) / quantum):
        return False
    for goal in goals:
        if goal.kind not in window["allowed_modes"]:
            return False
        intervals = [(w.start_s, w.end_s) for w in goal.windows] or [(0., horizon)]
        if not any(math.ceil(max(start, window["start_s"]) / quantum) * quantum + goal.duration_s
                   <= min(end, window["end_s"]) + 1e-8 for start, end in intervals):
            return False
    return True


def allocate_mission(intent, windows, *, groups=(), objective="feasibility", time_limit_s=30., node_limit=100000,
                     max_assignment_pairs=2_000_000):
    """Решить MILP, сохранив incumbent, bound и честный статус ограничения бюджета.

objective: feasibility, scientific_value, priority или urgency. Компоненты
никогда не складываются с неявными весами. None/NaN у запрошенной метрики — ошибка.
"""
    windows = validate_calendar(intent, windows)
    groups = deepcopy(list(groups))
    tasks, fixed = _tasks(intent, groups)
    if (objective not in {"feasibility", "scientific_value", "priority", "urgency"}
            or not 0 < time_limit_s <= 3600 or type(node_limit) is not int or not 1 <= node_limit <= 10_000_000
            or type(max_assignment_pairs) is not int or not 1 <= max_assignment_pairs <= 2_000_000):
        raise PlannerError("MISSION_ALLOCATION_CONFIG", "Задайте метрику и конечные бюджеты MILP")
    pairs, costs, occupancy = [], [], []
    by_task = [[] for _ in tasks]
    by_window = [[] for _ in windows]
    maximum_spans = {g["group_id"]: g.get("maximum_span_s", math.inf) for g in groups}
    for i, (_, goals, minimum_span) in enumerate(tasks):
        value = 0.
        if objective != "feasibility":
            values = [g.priority if objective == "priority" else g.parameters.get(objective) for g in goals]
            if any(type(v) not in (float, int) or not 0 <= v < math.inf for v in values):
                raise PlannerError("OBJECTIVE_UNAVAILABLE", "Цель не задаёт выбранную компоненту назначения", objective=objective)
            value = sum(values)
        for j, window in enumerate(windows):
            if minimum_span > maximum_spans.get(tasks[i][0], math.inf):
                continue
            if not _compatible(goals, minimum_span, window, intent.scenario.horizon_s):
                continue
            if len(pairs) >= max_assignment_pairs:
                raise PlannerError("COMPUTE_BUDGET", "Слишком много пар цель–окно; уточните доступные окна")
            k = len(pairs); pairs.append((i, j)); costs.append(-value)
            quantum = window["quantum_s"]
            occupancy.append(max(math.ceil(minimum_span / quantum), sum(math.ceil(g.duration_s / quantum) for g in goals)))
            by_task[i].append(k); by_window[j].append(k)
    lower, upper, row_ids, col_ids, coefficients = [], [], [], [], []

    def row(entries, low, high):
        index = len(lower); lower.append(low); upper.append(high)
        for column, coefficient in entries:
            row_ids.append(index); col_ids.append(column); coefficients.append(coefficient)

    for i, (_, goals, _) in enumerate(tasks):
        row([(k, 1.) for k in by_task[i]], 0. if all(g.optional for g in goals) else 1., 1.)
    for j, window in enumerate(windows):
        row([(k, occupancy[k]) for k in by_window[j]], 0., round((window["end_s"] - window["start_s"]) / window["quantum_s"]))
    task_for = {g.name: i for i, (_, goals, _) in enumerate(tasks) for g in goals}
    for constraint in intent.scenario.config.get("constraints", []):
        rule = constraint.get("expression", {})
        if constraint.get("kind") == "soft" or rule.get("kind") != "precedence":
            continue
        before, after = task_for.get(rule["before"]), task_for.get(rule["after"])
        if before is None or after is None or before == after:
            continue  # Связи с fixed blocks и внутренняя последовательность проверяются L2.
        row([(k, 1.) for k in by_task[after]] + [(k, -1.) for k in by_task[before]], -math.inf, 0.)
        for a in by_task[before]:
            for b in by_task[after]:
                wa, wb = windows[pairs[a][1]], windows[pairs[b][1]]
                if wa["start_s"] >= wb["end_s"]:
                    row([(a, 1.), (b, 1.)], 0., 1.)
    configuration = {"objective": objective, "time_limit_s": time_limit_s, "node_limit": node_limit,
                     "max_assignment_pairs": max_assignment_pairs}
    result = MissionAllocation(name="mission-allocation", intent=intent.clone(), windows=windows,
        groups=deepcopy(list(groups)), configuration=configuration,
        summary={"model": "binary_assignment_capacity_relaxation", "physical_validation": False,
                 "task_count": len(tasks), "goal_count": len(intent.goals.get_items()), "fixed_goal_count": len(fixed),
                 "assignment_pairs": len(pairs), "constraints": len(lower), "nonzeros": len(coefficients),
                 "full_gds_grid_cells_avoided": math.floor(intent.scenario.horizon_s / intent.scenario.time_quantum_s) * len(tasks)})
    assignment = None
    if pairs:
        matrix = coo_matrix((coefficients, (row_ids, col_ids)), shape=(len(lower), len(pairs))).tocsc()
        solved = milp(np.asarray(costs), integrality=np.ones(len(pairs)), bounds=Bounds(0., 1.),
                      constraints=LinearConstraint(matrix, lower, upper),
                      options={"time_limit": float(time_limit_s), "node_limit": node_limit, "mip_rel_gap": 0.})
        result.summary.update(solver_status=int(solved.status), solver_message=solved.message,
            objective_bound=None if solved.mip_dual_bound is None or not math.isfinite(solved.mip_dual_bound) else -float(solved.mip_dual_bound),
            mip_gap=None if solved.mip_gap is None or not math.isfinite(solved.mip_gap) else float(solved.mip_gap))
        if solved.x is not None:
            binary = np.rint(solved.x)
            lhs = matrix @ binary
            if (np.max(np.abs(solved.x - binary)) > 1e-6 or np.any(binary < 0) or np.any(binary > 1)
                    or np.any(lhs < np.asarray(lower) - 1e-7) or np.any(lhs > np.asarray(upper) + 1e-7)):
                raise PlannerError("MISSION_SOLVER_RESULT_INVALID", "Независимая проверка назначения не прошла")
            assignment = [pairs[k] for k in np.flatnonzero(binary)]
        result.status = "ALLOCATED" if assignment is not None else "INFEASIBLE_RELAXATION" if solved.status == 2 else "SEARCH_LIMIT"
        result.summary["optimal_for_relaxation"] = bool(solved.status == 0 and assignment is not None)
    else:
        impossible = any(not g.optional for _, goals, _ in tasks for g in goals)
        result.status = "INFEASIBLE_RELAXATION" if impossible else "ALLOCATED"
        assignment = None if impossible else []
        result.summary["optimal_for_relaxation"] = not impossible
    if assignment is not None:
        result.assignments = {w["window_id"]: [] for w in windows}
        selected = set()
        for i, j in assignment:
            members = [g.name for g in tasks[i][1]]
            result.assignments[windows[j]["window_id"]].extend(members); selected.update(members)
        result.omitted_goal_ids = sorted({g.name for _, goals, _ in tasks for g in goals} - selected)
        result.summary["assigned_goal_count"] = len(selected)
        chosen_pairs = set(assignment)
        result.summary["selected_objective_value"] = (-sum(costs[k] for k, p in enumerate(pairs) if p in chosen_pairs)
                                                      if objective != "feasibility" else None)
    result.summary["allocation_hash"] = allocation_hash(result)
    return result
