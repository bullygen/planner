"""Изменение наблюдений при сравнении ориентации и разгрузок маховиков."""


def start_at_reference(intent, reference, *, before=()):
    """Set the initial pointing and optionally require the reference before the listed exposures."""
    config = intent.snapshot.config
    config['soap_payload']['spacecraft']['quaternion'] = reference.parameters['target_quaternion_wxyz']
    config['transition']['idle_hold_parameters'] = {'additional_power_w': 0.}
    for on in before:
        config['constraints'].append({'name': 'reference-before-' + on.name, 'kind': 'hard',
            'expression': {'kind': 'precedence', 'before': reference.name, 'after': on.name}})


def add_wheel_unloads(intent):
    """Две разгрузки с измерением изменения импульса и обязательной стабилизацией."""
    from planner.plugins.scheduler.spacecraft.propulsion_actions import dump_and_stabilize

    scene = intent.snapshot
    config = scene.config
    payload = config["soap_payload"]
    # После первой разгрузки давление света и гравитационный момент
    # продолжают менять момент маховиков между наблюдениями.
    # Начальное состояние из soap_configuration — покой. Измеряем накопление
    # при разгоне, торможении и удержании под внешними моментами в самом опыте.
    engines = []
    for axis in range(3):
        for lever in (-1., 1.):
            for sign in (-1., 1.):
                position, velocity = [0.]*3, [0.]*3
                position[(axis+2) % 3] = lever
                velocity[(axis+1) % 3] = 2000.*sign
                engines.append({"position": position, "effective_exhaust_velocity_body_m_s": velocity,
                                "propellant_mass_kg": 2., "max_thrust_n": 2.})
    payload["control_systems"]["pulse_engines"] = {"count": len(engines), "parameters": engines}
    config["resources"].update(initial_propellant_kg=24., propellant_reserve_kg=1.)
    # Снять общий OFF первым, затем один раз навестись на источник.
    # Две научные экспозиции разделены разгрузкой и восстановлением наведения.
    points = list(intent.goals.get_items())
    science_pointing = points[0].parameters["target_quaternion_wxyz"]
    ons = [goal for goal in points if goal.target_id == points[0].target_id]
    refs = [goal for goal in points if goal.target_id != points[0].target_id]
    config["transition"]["max_native_evaluations"] = 36
    scene.horizon_s = 474.
    payload["simulation"].update(interval=scene.horizon_s, step=.25, output_step=1.)
    config["resources"]["base_power_w"][0]["end_s"] = scene.horizon_s
    for index in (1, 2):
        support, constraints = dump_and_stabilize(name=f"unload-{index}",
            dump_duration_s=20.,
            stabilization_duration_s=100., policy={"offset_s":70., "slope_s_per_mm_s":14.},
            delta_v_measure="total", target_quaternion_wxyz=science_pointing,
            pointing_tolerance_rad=ons[0].parameters["pointing_tolerance_rad"], wheel_residual_limits_nms=[1e-6]*4,
            angular_rate_limit_rad_s=1e-7, dump_power_w=0., stabilization_power_w=0.)
        for goal in support.get_items():
            intent.goals.add(goal)
        config["constraints"].extend(constraints)
    # Очерёдность нужна для измерения влияния разгрузки между двумя ON.
    sequence = [ref.name for ref in refs]
    sequence.extend([ons[0].name, "unload-1:dump", "unload-1:stabilize"])
    sequence.extend(goal.name for goal in ons[1:])
    sequence.append("unload-2:dump")
    for before, after in zip(sequence, sequence[1:]):
        if before == "unload-1:dump":
            continue  # Смежность уже задана dump_and_stabilize.
        config["constraints"].append({"name": f"{before}-before-{after}", "kind": "hard",
            "expression": {"kind": "precedence", "before": before, "after": after}})
    config["system_support_goal_ids"] = [goal.name for goal in intent.goals.get_items() if goal.kind != "point"]


def without_unloads(intent, world):
    """Оставить начальный OFF и экспозиции ON без разгрузок между наведениями."""
    from planner.domain import Goals

    config = intent.snapshot.config
    points = [g for g in intent.goals.get_items() if g.kind == 'point']
    intent.goals = Goals(name=intent.goals.name)
    for goal in points:
        intent.goals.add(goal)
    config.pop('system_support_goal_ids', None)
    config['constraints'] = [row for row in config['constraints'] if 'unload-' not in row['name']
                             and row['name'] != f'{points[-1].name}-before-{points[0].name}']
    config['soap_payload']['control_systems'].pop('pulse_engines', None)
    config['soap_payload']['simulation'].update(interval=88., step=.5)
    config['resources']['base_power_w'][0]['end_s'] = 88.
    config['resources'].update(initial_propellant_kg=100., propellant_reserve_kg=10.)
    config['transition']['max_native_evaluations'] = 12
    intent.snapshot.horizon_s = world['horizon_s'] = 88.
    start_at_reference(intent, points[-1], before=points[:-1])


def short_program(instrument, world):
    """Одна экспозиция на научном источнике с постоянным потоком, без опорного направления."""
    from planner.domain import Goals

    scene = instrument.snapshot
    config = scene.config
    first = next(iter(instrument.goals.get_items()))
    instrument.goals = Goals(name=instrument.goals.name)
    instrument.goals.add(first)
    scene.horizon_s = 8.
    config['soap_payload']['simulation']['interval'] = scene.horizon_s
    config['resources']['base_power_w'][0]['end_s'] = scene.horizon_s
    config['soap_payload']['spacecraft']['quaternion'] = first.parameters['target_quaternion_wxyz']
    config['transition'].pop('idle_hold_parameters', None)
    config['sources'] = [source for source in config['sources'] if source['source_id'] == first.target_id]
    # Сохраняем калибровку приёмника из мира, меняем только способ измерения.
    receiver = config['science']['radiometer']
    receiver.pop('line_spectrum', None)
    receiver.pop('on_off_pairs', None)
    receiver['sources'] = [source for source in receiver['sources'] if source['target_id'] == first.target_id]
    receiver['measurement_assumptions'] = 'unpolarized_unresolved_constant_flux; known_subtracted_baseline; fixed_system_noise_at_operating_point'
    instrument.provenance['instrument_inputs'] = 'explicit synthetic constant flux, sensitivity, bandwidth and independence'
    world['observations'] = [row for row in world['observations'] if row['id'] == first.name]
    world['components'] = [row for row in world['components'] if row['id'] != 'reference-direction']
    world['model_bindings'] = [row for row in world['model_bindings'] if row['component_id'] != 'reference-direction']


def right_section(instrument):
    index = instrument.provenance['screen']['right_polygon_index']
    return instrument.snapshot.config['soap_payload']['geometry']['polygons']['parameters'][index]


def configure_screen(project, *, right_y_m=None, compact=False, wheel_dumps=False):
    """Менять только заказанные параметры программы и рабочей секции."""
    import math
    from planner.client.study import world_input
    from planner.errors import PlannerError

    if compact and wheel_dumps:
        raise PlannerError("SUNSHADE_DUMPS_UNAVAILABLE", "Для разгрузок требуется полная программа ON/OFF")
    instrument = world_input(project, component='spacecraft')
    if right_y_m is not None:
        width = instrument.provenance['screen']['width_m']
        if type(right_y_m) not in (int, float) or not math.isfinite(right_y_m):
            raise PlannerError("SUNSHADE_POSITION_INVALID", "Координата правой секции должна быть конечной, в метрах")
        if right_y_m - width / 2 < 1. or right_y_m + width / 2 > 5.:
            raise PlannerError("SUNSHADE_POSITION_INVALID", "Секция пересекает центральную полосу или выходит за раму")
        right_section(instrument)['position'][1] = right_y_m
    if compact or wheel_dumps:
        world = world_input(project).data
        config = instrument.snapshot.config
        config['constraints'] = [row for row in config['constraints']
                                 if row['name'] not in ('reference-before-point-0', 'reference-before-point-1')]
        if compact:
            short_program(instrument, world)
        else:
            add_wheel_unloads(instrument)
        world['horizon_s'] = instrument.snapshot.horizon_s
    return project
