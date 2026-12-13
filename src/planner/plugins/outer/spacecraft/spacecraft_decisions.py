"""L1 spacecraft/SVLBI: roll свободных наблюдений, траекторий и калибровок.

Модель не добавляет MSB types/routines. Изменённые цели проходят штатные
L2–L4; длительность slew и допустимость не оцениваются по углу эвристически.
"""

import math
from copy import deepcopy

from planner.errors import PlannerError
from planner.plugins.scheduler.spacecraft.calibrations.roll import rolled_parameters


def selected_goals(intent, spec):
    """Разрешить явный goal_id либо группу goal_ids, включая service калибровки."""
    if 'goal_ids' in spec and 'goal_id' in spec:
        raise PlannerError('DECISION_INVALID', 'Задайте goal_id либо goal_ids')
    names = spec.get('goal_ids', [spec.get('goal_id')])
    if (not isinstance(names, list) or not names or any(not isinstance(n, str) or not n for n in names)
            or len(names) != len(set(names))):
        raise PlannerError('DECISION_INVALID', 'Roll требует непустой список разных целей')
    goals = {g.name: g for g in intent.goals.get_items()}
    if set(names) - goals.keys():
        raise PlannerError('DECISION_INVALID', 'Цель roll отсутствует в задаче')
    selected = {name: goals[name] for name in names}
    for goal in list(selected.values()):
        if goal.kind == 'calibration_scan' and goal.parameters.get('service_goal_id'):
            service_id = goal.parameters['service_goal_id']
            if service_id not in goals:
                raise PlannerError('DECISION_INVALID', 'Нет service связанной калибровки')
            selected[service_id] = goals[service_id]
    for goal in goals.values():
        if (goal.kind == 'calibration_scan' and goal.parameters.get('service_goal_id') in selected
                and goal.name not in selected):
            raise PlannerError('DECISION_INVALID', 'Roll service задаётся через связанную calibration_scan')
    return selected


class SpacecraftRoll:
    """Смещение rad от исходной ориентации каждой выбранной цели."""

    IMPLEMENTATION_FILES = {'roll': '../../scheduler/spacecraft/calibrations/roll.py',
        'orientation': '../../../physics/spacecraft/orientation.py', 'pointing': '../../twin/spacecraft/spacecraft_instrument.py',
        'sky_field': '../../../physics/spacecraft/sky_field.py',
        'calibration_catalogue': '../../../physics/astrometry/calibration.py',
        'single_dish_calibration': '../../scheduler/spacecraft/calibrations/options.py',
        'svlbi_calibration': '../../scheduler/spacecraft/calibrations/interferometry.py'}

    def validate(self, intent, variables):
        """Две переменные не должны независимо менять одну и ту же ориентацию."""
        names = set()
        for spec in variables:
            if spec['kind'] != 'roll':
                continue
            selected = selected_goals(intent, spec)
            if names.intersection(selected):
                raise PlannerError('DECISION_INVALID', 'Roll variables пересекаются по целям')
            names.update(selected)

    def apply(self, intent, spec, value):
        """Новое наведение/scan; каталог калибровок сохраняет исходный контракт."""
        if intent.scenario.scenario not in {'spacecraft', 'svlbi'} or spec.get('type', 'float') != 'float':
            raise PlannerError('DECISION_INVALID', 'Roll требует spacecraft/SVLBI и type=float')
        if type(value) not in (int, float) or not math.isfinite(value):
            raise PlannerError('DECISION_INVALID', 'Roll должен быть конечным углом в радианах')
        selected = selected_goals(intent, spec)
        config = intent.scenario.config
        affected = set(selected)
        affected.update(g.parameters['calibrates_goal_id'] for g in selected.values() if g.kind == 'calibration')
        protected = {a['goal_id'] for a in config.get('locked_actions', [])}
        protected.update(key for block in intent.blocks for key in block.goal_map.values())
        if intent.initial_schedule is not None:
            protected.update(a.goal_id for a in intent.initial_schedule.actions
                             if a.locked or a.start_s < config.get('past_until_s', 0.))
        if protected.intersection(affected):
            raise PlannerError('LOCKED_PLAN', 'Roll не изменяет прошлое и внутренности защищённого блока; сначала expand')
        allowed = {'point', 'spectral_survey', 'scan_bkna', 'scan_spacecraft', 'science_scan', 'calibration', 'calibration_scan', 'service_scan'}
        if any(g.kind not in allowed for g in selected.values()):
            raise PlannerError('DECISION_INVALID', 'Этот режим не определяет изменение ориентации через roll')
        orientation = config['orientation']
        calibrations = [g for g in selected.values() if g.kind in {'calibration', 'calibration_scan'}]
        calibration_ids = {g.name for g in calibrations}
        supports = {g.parameters.get('service_goal_id') for g in calibrations}
        for goal in selected.values():
            if goal.name not in calibration_ids and goal.name not in supports:
                goal.parameters = rolled_parameters(goal, orientation['telescope_axis_body'], value)
        for goal in calibrations:
            if goal.kind == 'calibration':
                from planner.plugins.scheduler.spacecraft.calibrations.options import calibration_options
                science = intent.goals.get(goal.parameters['calibrates_goal_id'])
                science.parameters['calibration_roll_offset_rad'] = value
                options, _ = calibration_options(intent.scenario, science)
            else:
                from planner.plugins.scheduler.spacecraft.calibrations.interferometry import calibration_options
                goal.parameters['roll_offset_rad'] = value
                options, _ = calibration_options(intent.scenario, intent.goals, goal)
            option = next((o for o in options if o['goal'].target_id == goal.target_id), None)
            if option is None:
                raise PlannerError('DECISION_INVALID', 'Исходный калибратор не соответствует действующему контракту')
            goal.parameters = deepcopy(option['goal'].parameters)
            if goal.kind == 'calibration_scan':
                selected[goal.parameters['service_goal_id']].parameters = deepcopy(option['service'].parameters)

    def repaired(self, spec, evaluation, requested):
        """Фактический угол из L2; все исполненные члены группы должны совпадать."""
        names = set(spec.get('goal_ids', [spec.get('goal_id')]))
        values = [a.parameters.get('roll_offset_rad') for a in evaluation.schedule.actions if a.goal_id in names]
        if not values:
            return requested
        if (any(type(v) not in (int, float) or not math.isfinite(v) for v in values)
                or any(not math.isclose(v, values[0], abs_tol=1e-12, rel_tol=0) for v in values)):
            raise PlannerError('REPAIRED_DECISION_MISSING', 'L2 не сохранил единый roll выбранной группы')
        return values[0]
