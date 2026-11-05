"""Spacecraft/SVLBI: единый контракт roll для целей L1 и калибраторов L2."""

import math
from copy import deepcopy

from mission_planner.errors import PlannerError
from mission_planner.physics.spacecraft.orientation import roll_attitudes
from mission_planner.physics.spacecraft.sky_field import field_axis_body
from mission_planner.plugins.twin.spacecraft.spacecraft_instrument import pointing_reference
from mission_planner.plugins.twin.spacecraft.spacecraft_instrument import validate_bkna_field


def rolled_parameters(goal, axis, offset_rad):
    """Угол относительно исходного контракта, а не накопление мутаций L1.

    Поле roll_offset_rad сохраняет уже применённое смещение. При новом
    значении поворачиваем на разность. Аппаратные пределы остаются в осях
    корпуса, а телесная команда scan преобразуется вместе с траекторией.
    """
    params = deepcopy(goal.parameters)
    previous = params.get('roll_offset_rad', 0.)
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in (offset_rad, previous)):
        raise PlannerError('ROLL_INPUT_INVALID', 'Смещение roll должно быть конечным числом радиан')
    if params.get('soap', {}).get('kind') not in {'stop', 'scan'}:
        raise PlannerError('ROLL_INPUT_INVALID', 'Roll применим к явному удержанию или сканированию корпуса')
    pointing_reference(params, goal.duration_s)
    if goal.kind == 'scan_bkna':
        validate_bkna_field(params)
    delta = offset_rad - previous
    rate = params['soap'].get('velocity_rad_s') if params['soap']['kind'] == 'scan' else None
    if params['soap']['kind'] == 'scan' and (rate is None or not params.get('attitude_trajectory')):
        raise PlannerError('ROLL_INPUT_INVALID', 'Scan требует команды скорости и полной опорной траектории')
    params['target_quaternion_wxyz'], rotated_rate = roll_attitudes(
        params['target_quaternion_wxyz'], axis, delta, rate)
    if params.get('attitude_trajectory') is not None:
        params['attitude_trajectory']['quaternion_wxyz'], _ = roll_attitudes(
            params['attitude_trajectory']['quaternion_wxyz'], axis, delta)
    if rotated_rate is not None:
        params['soap']['velocity_rad_s'] = rotated_rate
    params['roll_offset_rad'] = float(offset_rad)
    if goal.kind == 'scan_bkna':
        scan = params['instrument_contract']['scan']
        scan['field_axis_body'] = field_axis_body(scan['center_icrf_rad'], scan['position_angle_rad'],
                                                 params['target_quaternion_wxyz'])
        validate_bkna_field(params)
    pointing_reference(params, goal.duration_s)
    return params


def calibration_roll(goal, scenario, offset_rad=None):
    """Тот же offset при каждом построении кандидата и независимой проверке L2."""
    orientation = scenario.config['orientation']
    if offset_rad is not None:
        goal.parameters = rolled_parameters(goal, orientation['telescope_axis_body'], offset_rad)
    return goal
