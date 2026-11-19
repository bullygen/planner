"""Historical synthetic inputs used only for numerical regression."""



from planner.domain import Goals


KINDS = {"momentum_dump", "stabilize_after_dump"}

LINK_FIELDS = ("stabilization_goal_id", "dump_goal_id", "stabilization_policy", "delta_v_measure",
               "max_residual_wheel_momentum_nms", "max_angular_rate_rad_s", "soap",
               "target_quaternion_wxyz", "pointing_tolerance_rad", "requires_pointing",
               "pointing_at_end", "attitude_trajectory", "additional_power_w",
               "generated_momentum_dump", "momentum_start_index", "hold_before_dump")

def demo_intent(*, stabilization_s=70.):
    """Синтетическая разгрузка и короткая экспозиция; не flight hardware profile.

    Начальные 70 s намеренно могут оказаться недостаточными по native Δv:
    это пример обратной связи, а не заранее правильного расписания.
    """
    import numpy as np
    from planner.domain import TimeWindow
    from tests.planner.fixtures.spacecraft import demo_intent as spacecraft_demo
    from tests.planner.fixtures.interferometry import demo_resources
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
        dump_duration_s=20., stabilization_duration_s=stabilization_s, policy={'offset_s': 70., 'slope_s_per_mm_s': 14.}, delta_v_measure="total",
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
        "template": {"policy": {'offset_s': 70., 'slope_s_per_mm_s': 14.}, "delta_v_measure": "total",
            "target_quaternion_wxyz": list(config["soap_payload"]["spacecraft"]["quaternion"]),
            "pointing_tolerance_rad": 1e-4, "wheel_residual_limits_nms": [1e-4]*4,
            "angular_rate_limit_rad_s": 1e-6, "dump_power_w": 0., "stabilization_power_w": 0.}}
    science = source.goals.get("point-0").clone()
    science.parameters["pointing_tolerance_rad"] = 1e-4
    source.goals = Goals(name="science")
    source.goals.add(science)
    source.decisions["dump_start_indices"] = [-1]
    return source

from planner.plugins.scheduler.spacecraft.propulsion_actions import dump_and_stabilize
