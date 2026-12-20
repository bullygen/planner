"""L1 spacecraft/SVLBI: roll свободных наблюдений, траекторий и калибровок.

Модель не добавляет MSB types/routines. Изменённые цели проходят штатные
L2–L4; длительность slew и допустимость не оцениваются по углу эвристически.
"""

import math
from copy import deepcopy

from planner.errors import PlannerError
from planner.plugins.outer.optimization.goal_parameters import goals
from planner.plugins.scheduler.spacecraft.calibrations.roll import rolled_parameters
from planner.ports.schema import finite_number


def selected_goals(intent, spec):
    """Разрешить явный goal_id либо группу goal_ids, включая service калибровки."""
    selected = {goal.name: goal for goal in goals(intent, spec)}
    available = intent.goals.get_all()
    for goal in list(selected.values()):
        if goal.kind == 'calibration_scan' and goal.parameters.get('service_goal_id'):
            service_id = goal.parameters['service_goal_id']
            if service_id not in available:
                raise PlannerError('ROLL_SERVICE_INVALID', 'Нет service связанной калибровки')
            selected[service_id] = available[service_id]
    for goal in available.values():
        if (goal.kind == 'calibration_scan' and goal.parameters.get('service_goal_id') in selected
                and goal.name not in selected):
            raise PlannerError('ROLL_SERVICE_INVALID', 'Roll service задаётся через связанную calibration_scan')
    return selected


class SpacecraftRoll:
    """Смещение rad от исходной ориентации каждой выбранной цели."""

    IMPLEMENTATION_FILES = {'goal_parameters': '../optimization/goal_parameters.py',
        'roll': '../../scheduler/spacecraft/calibrations/roll.py',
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
                raise PlannerError('ROLL_TARGET_OVERLAP', 'Roll variables пересекаются по целям')
            names.update(selected)

    def apply(self, intent, spec, value):
        """Новое наведение/scan; каталог калибровок сохраняет исходный контракт."""
        if intent.snapshot.domain not in {'spacecraft', 'svlbi'} or spec.get('type', 'float') != 'float':
            raise PlannerError('ROLL_DOMAIN_INVALID', 'Roll требует spacecraft/SVLBI и type=float')
        if not finite_number(value):
            raise PlannerError('ROLL_DOMAIN_INVALID', 'Roll должен быть конечным углом в радианах')
        selected = selected_goals(intent, spec)
        config = intent.snapshot.config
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
            raise PlannerError('ROLL_MODE_UNSUPPORTED', 'Этот режим не определяет изменение ориентации через roll')
        orientation = config['orientation']
        calibrations = [g for g in selected.values() if g.kind in {'calibration', 'calibration_scan'}]
        supports = {g.parameters.get('service_goal_id') for g in calibrations}
        for goal in selected.values():
            if goal.kind not in {'calibration', 'calibration_scan'} and goal.name not in supports:
                goal.parameters = rolled_parameters(goal, orientation['telescope_axis_body'], value)
        for goal in calibrations:
            if goal.kind == 'calibration':
                from planner.plugins.scheduler.spacecraft.calibrations.options import calibration_options
                science = intent.goals.get(goal.parameters['calibrates_goal_id'])
                science.parameters['calibration_roll_offset_rad'] = value
                options, _ = calibration_options(intent.snapshot, science)
            else:
                from planner.plugins.scheduler.spacecraft.calibrations.interferometry import calibration_options
                goal.parameters['roll_offset_rad'] = value
                options, _ = calibration_options(intent.snapshot, intent.goals, goal)
            option = next((o for o in options if o['goal'].target_id == goal.target_id), None)
            if option is None:
                raise PlannerError('ROLL_CALIBRATOR_UNAVAILABLE', 'Исходный калибратор не соответствует действующему контракту')
            goal.parameters = deepcopy(option['goal'].parameters)
            if goal.kind == 'calibration_scan':
                selected[goal.parameters['service_goal_id']].parameters = deepcopy(option['service'].parameters)

    def repaired(self, spec, evaluation, requested):
        """Фактический угол из L2; все исполненные члены группы должны совпадать."""
        names = set(spec.get('goal_ids', [spec.get('goal_id')]))
        values = [a.parameters.get('roll_offset_rad') for a in evaluation.schedule.actions if a.goal_id in names]
        if not values:
            return requested
        if (any(not finite_number(v) for v in values)
                or any(not math.isclose(v, values[0], abs_tol=1e-12, rel_tol=0) for v in values)):
            raise PlannerError('REPAIRED_DECISION_MISSING', 'L2 не сохранил единый roll выбранной группы')
        return values[0]
