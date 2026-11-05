"""Общий для spacecraft/svlbi контракт разгрузки и восстановления наведения.

L2 проверяет порядок и защищённые параметры; L3 отдельно измеряет Δv и
необходимую длительность. Антенная сеть не использует этот контракт.
70+14Δv — проектное правило из vision_spacecraft/vision_svlbi, не закон механики.
"""

import math
from copy import deepcopy

from mission_planner.domain import Goals, ObservationGoal, Violation
from mission_planner.errors import PlannerError


KINDS = {"momentum_dump", "stabilize_after_dump"}
LINK_FIELDS = ("stabilization_goal_id", "dump_goal_id", "stabilization_policy", "delta_v_measure",
               "max_residual_wheel_momentum_nms", "max_angular_rate_rad_s", "soap",
               "target_quaternion_wxyz", "pointing_tolerance_rad", "requires_pointing",
               "pointing_at_end", "attitude_trajectory", "additional_power_w",
               "generated_momentum_dump", "momentum_start_index", "hold_before_dump")


def stabilization_after_dump(delta_v_mm_s, *, policy="nominal"):
    """Проектное время, s: 70+14Δv[mm/s] либо фиксированные 3600 s."""
    if type(delta_v_mm_s) not in (int, float) or not math.isfinite(delta_v_mm_s) or delta_v_mm_s < 0:
        raise PlannerError("DUMP_INVALID", "Δv разгрузки должна быть конечной и неотрицательной")
    if policy == "pessimistic":
        return 3600.
    if policy != "nominal":
        raise PlannerError("DUMP_INVALID", "Неизвестная политика стабилизации")
    return 70. + 14. * delta_v_mm_s


def dump_and_stabilize(*, name, window, dump_duration_s, stabilization_duration_s, policy, delta_v_measure,
                       target_quaternion_wxyz, pointing_tolerance_rad, wheel_residual_limits_nms,
                       angular_rate_limit_rad_s, dump_power_w, stabilization_power_w):
    """Две связанные цели и constraint соседства; длительность затем подтверждает L3.

    delta_v_measure явно выбирает total (сумма модулей приращений по шагам)
    либо net (модуль итогового вектора). Значение Δv не подставляется пользователем:
    L3 получает его из native telemetry при каждом причинном пересчёте.
    """
    if not isinstance(name, str) or not name or delta_v_measure not in ("total", "net"):
        raise PlannerError("DUMP_INVALID", "Нужны имя пары и явный способ измерения Δv: total/net")
    minimum = stabilization_after_dump(0., policy=policy)
    if not isinstance(wheel_residual_limits_nms, (list, tuple)):
        raise PlannerError("DUMP_INVALID", "Нужен список пределов остаточного момента маховиков")
    values = [dump_duration_s, stabilization_duration_s, angular_rate_limit_rad_s, *wheel_residual_limits_nms]
    if (not wheel_residual_limits_nms or any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0 for x in values)
            or stabilization_duration_s < minimum):
        raise PlannerError("DUMP_INVALID", "Нужны положительные длительности/допуски и минимальное время стабилизации")
    if any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in (dump_power_w, stabilization_power_w)):
        raise PlannerError("DUMP_INVALID", "Укажите конечную неотрицательную дополнительную мощность обоих режимов")
    from mission_planner.plugins.twin.spacecraft.spacecraft_instrument import pointing_reference
    reference = {"target_quaternion_wxyz": deepcopy(target_quaternion_wxyz), "pointing_tolerance_rad": pointing_tolerance_rad}
    pointing_reference(reference, stabilization_duration_s)
    dump, stabilize = name + ":dump", name + ":stabilize"
    common = {"produces_observations": False, "stabilization_policy": policy, "delta_v_measure": delta_v_measure}
    goals = Goals(name=name)
    goals.add(ObservationGoal(name=dump, kind="momentum_dump", target_id="spacecraft", duration_s=dump_duration_s,
        resources=["spacecraft"], windows=[window.clone()],
        parameters=dict(common, soap={"kind": "dump"}, stabilization_goal_id=stabilize,
                        max_residual_wheel_momentum_nms=list(wheel_residual_limits_nms), additional_power_w=dump_power_w)))
    goals.add(ObservationGoal(name=stabilize, kind="stabilize_after_dump", target_id="spacecraft", duration_s=stabilization_duration_s,
        resources=["spacecraft"], windows=[window.clone()],
        parameters=dict(common, **reference, soap={"kind": "stop"}, dump_goal_id=dump, requires_pointing=True,
                        max_angular_rate_rad_s=angular_rate_limit_rad_s, additional_power_w=stabilization_power_w)))
    constraint = {"name": name + ":adjacent", "kind": "hard", "approval_state": "draft",
                  "expression": {"kind": "precedence", "before": dump, "after": stabilize,
                                                              "min_gap_s": 0., "max_gap_s": 0.}}
    return goals, [constraint]


def propulsion_actions(schedule):
    """Выделить команды КА; переименование kind не позволяет скрыть SOAP dump."""
    if schedule.scenario.scenario not in {"spacecraft", "svlbi"}:
        return []
    return [a for a in schedule.actions if a.kind in KINDS or a.parameters.get("soap", {}).get("kind") == "dump"]


def propulsion_sequence_violations(schedule, *, allow_pending=False):
    """Проверить пару и запрет науки; terminal prefix может закончиться самой разгрузкой."""
    if schedule.scenario.config.get('dump_stabilization_failures'):
        from mission_planner.plugins.twin.spacecraft.spacecraft_dump_failures import compile_events
        compile_events(schedule.scenario, schedule.scenario.config['dump_stabilization_failures'],
                       schedule=schedule, prefix=allow_pending, history=True)
    actions = propulsion_actions(schedule)
    by_goal = {a.goal_id: a for a in actions}
    goals = {g.name: g for g in schedule.goals.get_items()}
    errors = []

    def fail(code, message, action):
        errors.append(Violation(name=f"propulsion-sequence-{len(errors)}", code=code, message=message,
            activity_ids=[action.name], time_range=[action.start_s, action.get_end_s()]))

    for action in actions:
        p = action.parameters
        goal = goals.get(action.goal_id)
        if goal and any(p.get(k) != goal.parameters.get(k) for k in LINK_FIELDS):
            fail("DUMP_CONTRACT_CHANGED", "Связи и параметры разгрузки должны совпадать с целью", action)
        if (p.get("produces_observations") or p.get("recording_streams") or p.get("bands") or
                "spacecraft" not in action.resources):
            fail("DUMP_RESOURCE_CONTRACT", "Разгрузка/стабилизация занимают КА и не выполняют наблюдений", action)
        if p.get("stabilization_policy") not in ("nominal", "pessimistic") or p.get("delta_v_measure") not in ("total", "net"):
            fail("DUMP_POLICY_INVALID", "Укажите политику стабилизации и способ измерения Δv", action)
        if action.kind == "momentum_dump":
            residual = p.get("max_residual_wheel_momentum_nms")
            count = schedule.scenario.config.get("soap_payload", {}).get("control_systems", {}).get("reaction_wheels", {}).get("count")
            if (not isinstance(residual, list) or len(residual) != count or
                    any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0 for x in residual)):
                fail("DUMP_RESIDUAL_INVALID", "Нужен положительный предел остаточного момента каждого маховика", action)
            link = p.get("stabilization_goal_id")
            following = by_goal.get(link) if isinstance(link, str) else None
            if following is None and allow_pending and math.isclose(schedule.scenario.horizon_s, action.get_end_s(), abs_tol=1e-8, rel_tol=0):
                if isinstance(link, str) and link and p.get("soap") == {"kind": "dump"}:
                    continue
            if (following is None or following.kind != "stabilize_after_dump" or
                    following.parameters.get("dump_goal_id") != action.goal_id or p.get("soap") != {"kind": "dump"}):
                fail("DUMP_STABILIZATION_REQUIRED", "После разгрузки обязательна связанная стабилизация", action)
                continue
            if not math.isclose(following.start_s, action.get_end_s(), abs_tol=1e-8, rel_tol=0):
                fail("DUMP_STABILIZATION_ORDER", "Стабилизация начинается сразу после разгрузки", following)
            if any(p.get(k) != following.parameters.get(k) for k in ("stabilization_policy", "delta_v_measure")):
                fail("DUMP_POLICY_INVALID", "Оба действия должны использовать одну политику стабилизации", following)
            for science in schedule.actions:
                if science.parameters.get("produces_observations") and science.start_s < following.get_end_s() and science.get_end_s() > action.start_s:
                    fail("DUMP_RECOVERY_WINDOW", "Наблюдение попало в разгрузку или стабилизацию", science)
        elif action.kind == "stabilize_after_dump":
            link = p.get("dump_goal_id")
            before = by_goal.get(link) if isinstance(link, str) else None
            rate = p.get("max_angular_rate_rad_s")
            if (before is None or before.kind != "momentum_dump" or before.parameters.get("stabilization_goal_id") != action.goal_id
                    or p.get("soap") != {"kind": "stop"} or p.get("requires_pointing") is not True):
                fail("DUMP_STABILIZATION_LINK", "Удержание должно ссылаться на свою разгрузку и проверять наведение", action)
            if type(rate) not in (int, float) or not math.isfinite(rate) or rate <= 0:
                fail("DUMP_STABILIZATION_RATE", "Нужен положительный конечный допуск угловой скорости после стабилизации", action)
            if p.get("stabilization_policy") in ("nominal", "pessimistic") and action.duration_s < stabilization_after_dump(0., policy=p["stabilization_policy"]):
                fail("DUMP_STABILIZATION_DURATION", "Стабилизация короче минимального времени выбранной политики", action)
        else:
            fail("DUMP_KIND_INVALID", "SOAP dump должен быть действием momentum_dump", action)
    return errors


def demo_intent(*, stabilization_s=70.):
    """Синтетическая разгрузка и короткая экспозиция; не flight hardware profile.

    Начальные 70 s намеренно могут оказаться недостаточными по native Δv:
    это пример обратной связи, а не заранее правильного расписания.
    """
    import numpy as np
    from mission_planner.domain import TimeWindow
    from mission_planner.scenarios.spacecraft.spacecraft import demo_intent as spacecraft_demo
    from mission_planner.scenarios.svlbi import demo_resources
    source = spacecraft_demo(exposure_s=3., scan_count=1)
    source.name = "dump-stabilization-demo"
    source.scenario.horizon_s = 140.
    config = source.scenario.config
    payload = config["soap_payload"]
    payload["simulation"].update(interval=140., step=.25, output_step=.25)
    payload["forces"] = {key: False for key in payload["forces"]}
    wheel = payload["control_systems"]["reaction_wheels"]["parameters"][0]
    wheel.update(initial_speed=[100., -50., 25., -75.], dump_speed=.2)
    engines = []
    for axis in range(3):
        for lever in (-1., 1.):
            for exhaust in (-1., 1.):
                r, ve = np.zeros(3), np.zeros(3)
                r[(axis + 2) % 3], ve[(axis + 1) % 3] = lever, 2000. * exhaust
                engines.append({"position": r.tolist(), "effective_exhaust_velocity_body_m_s": ve.tolist(),
                                "propellant_mass_kg": 2., "max_thrust_n": 2.})
    payload["control_systems"]["pulse_engines"] = {"count": len(engines), "parameters": engines}
    config["resources"] = demo_resources(140.)
    config["resources"].update(initial_propellant_kg=24., propellant_reserve_kg=1.)
    goals, constraints = dump_and_stabilize(name="recovery", window=TimeWindow(name="recovery", start_s=1., end_s=120.),
        dump_duration_s=20., stabilization_duration_s=stabilization_s, policy="nominal", delta_v_measure="total",
        target_quaternion_wxyz=payload["spacecraft"]["quaternion"], pointing_tolerance_rad=1e-5,
        wheel_residual_limits_nms=[1e-6]*4, angular_rate_limit_rad_s=1e-7,
        dump_power_w=0., stabilization_power_w=0.)
    goals.get("recovery:dump").windows = [TimeWindow(name="dump", start_s=1., end_s=21.)]
    science = source.goals.get_items()[0].clone()
    science.windows = [TimeWindow(name="science", start_s=120., end_s=123.)]
    goals.add(science)
    config["constraints"] = constraints
    source.goals = goals
    return source


def automatic_demo_intent():
    """Синтетический L2 поиск перед hard limit, с native моментом солнечного давления.

    Предел 0.9 N m s — явно искусственное ограничение этого короткого примера,
    не предел flight маховика. Начальный момент каждого ротора ниже него.
    Геометрия/SRP принадлежат установленному SOAP; модель момента в Python отсутствует.
    """
    source = demo_intent()
    source.name = "automatic-dump-demo"
    config = source.scenario.config
    initial = config["soap_payload"]["control_systems"]["reaction_wheels"]["parameters"][0]
    initial["initial_speed"] = [37.5, 12.5, -37.5, -12.5]
    config["soap_payload"]["forces"]["solar_pressure_torque"] = True
    config["wheel_momentum_limits_nms"] = [.9]*4
    config["transition"]["idle_hold_parameters"] = {"additional_power_w": 0.}
    config["constraints"] = []
    config["momentum_management"] = {"start_grid_s": [120., 1.], "duration_grid_s": [1., 20.],
        "max_dumps": 1, "max_candidates": 20, "max_duration_updates": 3,
        "selection_order": "first_feasible_in_grid_order",
        "template": {"policy": "nominal", "delta_v_measure": "total",
            "target_quaternion_wxyz": list(config["soap_payload"]["spacecraft"]["quaternion"]),
            "pointing_tolerance_rad": 1e-4, "wheel_residual_limits_nms": [1e-4]*4,
            "angular_rate_limit_rad_s": 1e-6, "dump_power_w": 0., "stabilization_power_w": 0.}}
    science = source.goals.get("point-0").clone()
    science.parameters["pointing_tolerance_rad"] = 1e-4
    source.goals = Goals(name="science")
    source.goals.add(science)
    source.decisions["dump_start_indices"] = [-1]
    return source
