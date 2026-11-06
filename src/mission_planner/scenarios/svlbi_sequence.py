"""Контракт цепочки КРСДБ для L2, L3 masks и L4.

Только svlbi и импортированные fixed_session_id в spacecraft. Антенная сеть
не требует service_scan, калибровки тройками или ресурсной модели КА.
Проверка порядка не является моделью точности переноса калибровки.
"""

import math

from mission_planner.domain import Violation

KINDS = {"science_scan", "calibration_scan", "service_scan"}
LINK_FIELDS = ("batch_anchor_goal_id", "scan_index", "service_goal_id", "services_goal_id", "receiver_mode",
               "calibration_goal_id", "calibrates_goal_ids", "calibration_request")


def sequence_actions(schedule):
    """Выделить именно КРСДБ, включая сеансы внутри общей миссии КА."""
    return [a for a in schedule.actions if a.kind in KINDS and (
        schedule.scenario.scenario == "svlbi" or
        schedule.scenario.scenario == "spacecraft" and a.parameters.get("fixed_session_id") is not None)]


def sequence_violations(schedule, *, allow_pending=False, geometry_only=False):
    """Полная ручная проверка; prefix probe может ожидать будущий scan/calibration.

    Даже prefix не может пропустить предшествующее обслуживание, переставить
    сканы или перейти к четвёртому скану до завершения калибровки тройки.
    """
    actions = sequence_actions(schedule)
    by_goal = {a.goal_id: a for a in actions}
    goals = {g.name: g for g in schedule.goals.get_items()}
    from mission_planner.scenarios.svlbi_receivers import mode_violations
    errors, batches = mode_violations(schedule), {}
    from mission_planner.scenarios.svlbi_order import order_violations
    errors.extend(order_violations(schedule, allow_pending=allow_pending))

    def fail(code, message, action):
        errors.append(Violation(name=f"svlbi-sequence-{len(errors)}", code=code, message=message,
            activity_ids=[action.name], time_range=[action.start_s, action.get_end_s()]))

    for action in actions:
        params = action.parameters
        goal = goals.get(action.goal_id)
        if goal and any(params.get(k) != goal.parameters.get(k) for k in LINK_FIELDS):
            fail("SVLBI_LINK_CHANGED", "Связи действия не совпадают с контрактом цели", action)
        if any(params.get(k) is not None and (not isinstance(params[k], str) or not params[k])
               for k in ("service_goal_id", "services_goal_id", "calibration_goal_id")):
            fail("SVLBI_LINK_INVALID", "Ссылка действия должна быть непустым ID", action)
            continue
        anchor = params.get("batch_anchor_goal_id")
        if not isinstance(anchor, str) or not anchor:
            fail("SVLBI_BATCH_MISSING", "Укажите batch_anchor_goal_id для цепочки КРСДБ", action)
            continue
        batches.setdefault(anchor, []).append(action)
        if action.kind == "service_scan":
            target = by_goal.get(params.get("services_goal_id"))
            power = params.get("additional_power_w")
            if (action.duration_s < 1 or params.get("produces_observations") is not False
                    or not params.get("requires_pointing") or params.get("soap", {}).get("kind") != "stop"
                    or params.get("bands") or params.get("recording_streams")
                    or type(power) not in (int, float) or not math.isfinite(power) or power < 0):
                fail("SVLBI_SERVICE_INVALID", "Service ≥1 s удерживает наведение без научной записи", action)
            if target is None:
                if not allow_pending:
                    fail("SVLBI_SERVICE_ORPHAN", "Обслуживание не связано с исполненным сканом", action)
            elif (target.kind not in {"science_scan", "calibration_scan"} or target.parameters.get("service_goal_id") != action.goal_id
                  or target.parameters.get("batch_anchor_goal_id") != anchor):
                fail("SVLBI_SERVICE_LINK", "Нужна взаимная ссылка service ↔ scan", action)
            continue
        bands = params.get("bands")
        if (not isinstance(bands, list) or not bands or any(not isinstance(b, str) for b in bands)
                or len(set(bands)) != len(bands) or not params.get("produces_observations")):
            fail("SVLBI_SCAN_INVALID", "Укажите уникальные полосы и научную запись скана", action)
        service = by_goal.get(params.get("service_goal_id"))
        if (service is None or service.kind != "service_scan" or service.parameters.get("services_goal_id") != action.goal_id
                or service.parameters.get("batch_anchor_goal_id") != anchor or service.target_id != action.target_id
                or set(service.resources) != set(action.resources)
                or service.parameters.get("target_quaternion_wxyz") != params.get("target_quaternion_wxyz")
                or service.parameters.get("pointing_tolerance_rad") != params.get("pointing_tolerance_rad")
                or not math.isclose(service.get_end_s(), action.start_s, abs_tol=1e-8, rel_tol=0)):
            fail("SVLBI_SERVICE_REQUIRED", "Перед каждым сканом нужно своё обслуживание с тем же наведением без разрыва", action)
        if action.kind == "science_scan" and not 10 <= action.duration_s <= 300:
            fail("SVLBI_SCAN_DURATION", "Научный скан КРСДБ должен длиться 10..300 s", action)

    if errors:
        return errors
    for anchor, members in batches.items():
        scans = [a for a in members if a.kind == "science_scan"]
        calibrations = [a for a in members if a.kind == "calibration_scan"]
        if not scans:
            if not allow_pending:
                fail("SVLBI_BATCH_EMPTY", "В batch отсутствуют научные сканы", members[0])
            continue
        if any(type(a.parameters.get("scan_index")) is not int for a in scans):
            fail("SVLBI_SCAN_ORDER", "Задайте целые scan_index от нуля", scans[0])
            continue
        scans.sort(key=lambda a: a.parameters["scan_index"])
        if [a.parameters["scan_index"] for a in scans] != list(range(len(scans))) or scans[0].goal_id != anchor:
            fail("SVLBI_SCAN_ORDER", "Batch должен содержать последовательные индексы и ссылку на первый scan", scans[0])
            continue
        if any(not math.isclose(a.duration_s, scans[0].duration_s, abs_tol=1e-8, rel_tol=0) for a in scans):
            fail("SVLBI_SCAN_DURATION", "Внутри batch научные сканы имеют одинаковую длительность", scans[0])
        if any(b.start_s < a.get_end_s() - 1e-8 for a, b in zip(scans, scans[1:])):
            fail("SVLBI_SCAN_ORDER", "Научные сканы переставлены относительно scan_index", scans[0])
        used = set()
        for begin in range(0, len(scans), 3):
            triplet = scans[begin:begin + 3]
            ids = [a.parameters.get("calibration_goal_id") for a in triplet]
            if len(triplet) < 3:
                if not allow_pending and any(value is not None for value in ids):
                    fail("SVLBI_CALIBRATION_LINK", "Ссылка калибровки указывает на неполную тройку", triplet[0])
                continue
            if any(not isinstance(value, str) or not value for value in ids) or len(set(ids)) != 1:
                fail("SVLBI_CALIBRATION_REQUIRED", "Три научных скана должны ссылаться на общую калибровку", triplet[-1])
                continue
            calibration = by_goal.get(ids[0])
            if calibration is None and allow_pending and begin + 3 == len(scans):
                continue
            if (calibration is None or calibration.kind != "calibration_scan"
                    or calibration.parameters.get("batch_anchor_goal_id") != anchor
                    or calibration.parameters.get("calibrates_goal_ids") != [a.goal_id for a in triplet]
                    or any(set(calibration.parameters.get("bands", [])) != set(a.parameters.get("bands", [])) for a in triplet)):
                fail("SVLBI_CALIBRATION_LINK", "Калибровка должна ссылаться на эту тройку и покрывать её полосы", triplet[-1])
                continue
            used.add(calibration.goal_id)
            if (calibration.start_s < triplet[-1].get_end_s() - 1e-8 or
                    begin + 3 < len(scans) and calibration.get_end_s() > scans[begin + 3].start_s + 1e-8):
                fail("SVLBI_CALIBRATION_ORDER", "Калибровка выполняется после тройки и до следующего научного скана", calibration)
        for calibration in calibrations:
            if calibration.goal_id not in used:
                fail("SVLBI_CALIBRATION_ORPHAN", "Калибровка не соответствует полной тройке сканов", calibration)
    if not errors:
        from mission_planner.scenarios.svlbi_calibration import calibration_violations
        errors.extend(calibration_violations(schedule, geometry_only=geometry_only))
    return errors


def execution_dependencies(schedule, executed_actions, *, allow_pending=False):
    """Вернуть реально пригодные действия и причины исключения зависимых scans.

    L3 prefix может ещё не содержать будущую калибровку. L4 всегда требует
    её исполнения. Отказ одного science scan не аннулирует другие измерения;
    отказ общей калибровки исключает всю связанную тройку.
    """
    requested = sequence_actions(schedule)
    present = {a.goal_id for a in requested}
    usable = {a.goal_id for a in executed_actions}
    errors = []

    def reject(action, code, message):
        usable.discard(action.goal_id)
        errors.append(Violation(name=f"svlbi-execution-{len(errors)}", code=code, message=message,
            activity_ids=[action.name], time_range=[action.start_s, action.get_end_s()]))

    for action in requested:
        if action.kind in {"science_scan", "calibration_scan"} and action.goal_id in usable:
            if action.parameters.get("service_goal_id") not in usable:
                reject(action, "SVLBI_SERVICE_NOT_EXECUTED", "Обслуживание скана не подтверждено L3")
    for action in requested:
        if action.kind != "science_scan" or action.goal_id not in usable:
            continue
        calibration = action.parameters.get("calibration_goal_id")
        if calibration is not None and calibration not in usable and (not allow_pending or calibration in present):
            reject(action, "SVLBI_CALIBRATION_NOT_EXECUTED", "Калибровка этой тройки не подтверждена L3")
    return [a for a in executed_actions if a.goal_id in usable], errors
