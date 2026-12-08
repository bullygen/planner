"""Связанные наблюдения, обслуживание прибора и периодическая калибровка."""

def observation_sequence(
    science_source_id,
    calibrator_id,
    *,
    scan_count,
    scan_duration_s,
    service_s,
    calibration_duration_s,
    bands,
    routine_parameters,
    calibration_parameters,
    service_parameters,
    batch_id="svlbi-batch",
):
    """от L1 к L2: явные service/scan/triplet calibration, без оценки времени slew.

    routine_parameters и calibration_parameters задают разные наведения и
    запись. service_parameters задаёт собственную мощность обслуживания;
    только его наведение/stop наследуются от следующего скана. Сервис не
    записывает научные данные. После него скан начинается без дополнительной
    паузы; произвольная пауза и native slew допускаются перед обслуживанием.
    """
    import math
    from copy import deepcopy
    from planner.domain import Goals, ObservationGoal
    from planner.errors import PlannerError

    if (
        type(scan_count) is not int
        or scan_count < 1
        or (not batch_id)
        or (not bands)
        or any(
            (
                type(v) not in (float, int) or not math.isfinite(v)
                for v in (scan_duration_s, service_s, calibration_duration_s)
            )
        )
        or (not 10 <= scan_duration_s <= 300)
        or (service_s < 1)
        or (calibration_duration_s <= 0)
    ):
        raise PlannerError("SCAN_BATCH_INVALID", "Нарушены scan/service/calibration интервалы")
    if (
        set(service_parameters) != {"additional_power_w"}
        or type(service_parameters["additional_power_w"]) not in (float, int)
        or (not math.isfinite(service_parameters["additional_power_w"]))
        or (service_parameters["additional_power_w"] < 0)
    ):
        raise PlannerError(
            "SCAN_BATCH_INVALID",
            "Укажите дополнительную мощность service; запись и полосы ему не назначаются",
        )
    goals, constraints, previous = (Goals(name=batch_id), [], None)
    anchor = f"{batch_id}:science-0"

    def append(name, target, kind, duration, parameters, *, adjacent=False):
        """Порядок задаётся hard precedence; начальные даты остаются решениями GDS."""
        nonlocal previous
        goals.add(
            ObservationGoal(
                name=name,
                target_id=target,
                kind=kind,
                duration_s=duration,
                resources=["spacecraft"],
                parameters=deepcopy(parameters),
            )
        )
        if previous:
            constraints.append(
                {
                    "name": f"before-{name}",
                    "kind": "hard",
                    "approval_state": "draft",
                    "owner": "scenario",
                    "evidence_refs": ["vision_svlbi:scan-calibration"],
                    "expression": {
                        "kind": "precedence",
                        "before": previous,
                        "after": name,
                        "min_gap_s": 0.0,
                        **({"max_gap_s": 0.0} if adjacent else {}),
                    },
                }
            )
        previous = name

    def scan(name, target, kind, duration, parameters):
        service = "service-for-" + name
        params = deepcopy(parameters)
        params.update(
            bands=list(bands),
            produces_observations=True,
            batch_id=batch_id,
            batch_anchor_goal_id=anchor,
            service_goal_id=service,
        )
        support = dict(
            service_parameters,
            soap={"kind": "stop"},
            requires_pointing=True,
            produces_observations=False,
            services_goal_id=name,
            batch_anchor_goal_id=anchor,
            target_quaternion_wxyz=deepcopy(params["target_quaternion_wxyz"]),
            pointing_tolerance_rad=params["pointing_tolerance_rad"],
        )
        append(service, target, "service_scan", service_s, support)
        append(name, target, kind, duration, params, adjacent=True)

    for index in range(scan_count):
        parameters = dict(routine_parameters, scan_index=index)
        if index // 3 < scan_count // 3:
            parameters["calibration_goal_id"] = f"{batch_id}:calibration-{index // 3}"
        scan(f"{batch_id}:science-{index}", science_source_id, "science_scan", scan_duration_s, parameters)
        if (index + 1) % 3 == 0:
            scan(
                f"{batch_id}:calibration-{index // 3}",
                calibrator_id,
                "calibration_scan",
                calibration_duration_s,
                dict(
                    calibration_parameters,
                    calibrates_goal_ids=[f"{batch_id}:science-{i}" for i in range(index - 2, index + 1)],
                ),
            )
    return (goals, constraints)
