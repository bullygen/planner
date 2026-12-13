"""L2 spacecraft/svlbi: явные команды удержания в паузах до наблюдения.

Антенная сеть не использует этот модуль. Удержание включается только контрактом
transition.idle_hold_parameters; его допустимость и ресурсы проверяет SOAP/L3.
"""

import math
from copy import deepcopy

from planner.domain import Action
from planner.errors import PlannerError
from planner.ports.schema import finite_number


def generated_control(item):
    """Автоматическое перенаведение или удержание перед целевым действием."""
    return item.parameters.get('generated_transition') or item.parameters.get('generated_idle_hold')


def control_target(action):
    """Цель, для которой выполняется перенаведение или удержание."""
    return action.parameters.get('transition_to', action.parameters.get('hold_for'))


def prepare_controls(intent, window=None):
    """Перед новым поиском удалить свободные автопереходы старого решения.

    Они вычисляются заново по полному prefix после изменения целей L1.
    Locked/past, блоки и сохранённая часть local window остаются защищёнными.
    Старое расписание используется только как начальные размещения GDS.
    """
    if intent.scenario.scenario not in {'spacecraft', 'svlbi'}:
        return intent
    config = intent.scenario.config
    fixed = {a['goal_id']: a for a in config.get('locked_actions', [])}
    added_fixed = False
    if intent.initial_schedule is not None:
        for action in intent.initial_schedule.actions:
            if action.locked or action.start_s < config.get('past_until_s', 0.):
                payload = action.to_dict()
                if action.goal_id in fixed and fixed[action.goal_id] != payload:
                    raise PlannerError('LOCKED_PLAN', 'Два разных сохранённых состояния locked/past действия')
                added_fixed |= action.goal_id not in fixed
                fixed[action.goal_id] = payload
    protected = set(fixed)
    protected.update(key for block in intent.blocks for key in block.goal_map.values())
    if window:
        protected.update(a.goal_id for a in window.preserved)
    removed = [g.name for g in intent.goals.get_items() if g.name not in protected and generated_control(g)]
    if not removed and not added_fixed:
        return intent
    from planner.domain.plans import clone_search_intent
    result = clone_search_intent(intent)
    for name in removed:
        result.goals.remove(name)
    if added_fixed:
        result.scenario.config['locked_actions'] = deepcopy(list(fixed.values()))
    return result


def idle_hold_actions(actions, configuration, *, start_s=0., end_s=math.inf):
    """Материализовать stop в свободной паузе перед stop-наблюдением.

SOAP stop гасит скорость и удерживает текущую ориентацию. Он не заменяет slew:
ожидаемый quaternion и допуск следующего наблюдения независимо проверяются L3.
Перед dump удержание включается только явным hold_before_dump с целевой
ориентацией; это вход автоматической разгрузки. Паузы перед scan/slew здесь
не меняются. Следующее наблюдение и удержание
получают отдельные цели, мощности и маски исполнения.
"""
    parameters = configuration.get("transition", {}).get("idle_hold_parameters")
    if parameters is None:
        return []
    power = parameters.get("additional_power_w") if isinstance(parameters, dict) else None
    if (not isinstance(parameters, dict) or set(parameters) - {"additional_power_w"}
            or not finite_number(power) or power < 0):
        raise PlannerError("IDLE_HOLD_CONFIG_INVALID", "Укажите конечную неотрицательную additional_power_w для удержания")
    generated, previous_end = [], max(start_s, configuration.get("past_until_s", 0.))
    names = {action.name for action in actions}
    for action in sorted(actions, key=lambda a: (a.start_s, a.name)):
        request = action.parameters
        mode = request.get("soap", {}).get("kind")
        if mode == 'none' and 'spacecraft' not in action.resources:
            continue  # Параллельная аппаратура не занимает линию команд корпуса.
        hold_requested = (mode == "stop" and (request.get("requires_pointing") or request.get("produces_observations"))
                          or mode == "dump" and request.get("hold_before_dump") is True)
        if (previous_end + 1e-8 < action.start_s <= end_s and hold_requested
                and not request.get("generated_idle_hold")):
            if "target_quaternion_wxyz" not in request or "pointing_tolerance_rad" not in request:
                raise PlannerError("PHYSICAL_INPUT_MISSING", "Удержание требует quaternion и допуска наблюдения")
            name = "hold-before-" + action.goal_id
            if name in names:
                raise PlannerError("CONTROL_ACTION_ID_CONFLICT", "Имя автоматического удержания уже занято", action=name)
            names.add(name)
            values = deepcopy(parameters)
            values.update(soap={"kind": "stop"}, produces_observations=False, requires_pointing=True,
                          target_quaternion_wxyz=deepcopy(request["target_quaternion_wxyz"]),
                          pointing_tolerance_rad=request["pointing_tolerance_rad"],
                          generated_idle_hold=True, hold_for=action.goal_id)
            generated.append(Action(name=name, goal_id=name, target_id=action.target_id, kind="attitude_hold",
                                    start_s=previous_end, duration_s=action.start_s - previous_end,
                                    resources=["spacecraft"], parameters=values))
        previous_end = max(previous_end, action.get_end_s())
    return generated
