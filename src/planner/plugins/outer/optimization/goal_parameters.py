"""L1 parameters and explicit alternatives shared by actions in every domain."""

from copy import deepcopy
import math

from planner.errors import PlannerError
from planner.storage.local_project_store import digest


def goals(context, spec):
    """Resolve the user-selected goal group; never infer an experiment or a batch."""
    ids = spec.get('goal_ids', [spec['goal_id']] if 'goal_id' in spec else [])
    if not isinstance(ids, list) or not ids or any(not isinstance(key, str) for key in ids) or len(set(ids)) != len(ids):
        raise PlannerError('DECISION_INVALID', 'Нужны различные goal_ids либо один goal_id')
    return [context.goals.get(key) for key in ids]


def read(parameters, path):
    """An empty path selects the full parameter object; other paths select existing fields."""
    for key in path:
        parameters = parameters[key]
    return parameters


def assign_path(container, path, value):
    """Изменить существующее поле JSON по списку ключей, без eval и создания ключей."""
    if not path:
        raise PlannerError("DECISION_INVALID", "Пустой путь decision variable")
    target = read(container, path[:-1])
    if isinstance(target, dict) and path[-1] not in target:
        raise PlannerError("DECISION_INVALID", "Параметр отсутствует в схеме")
    target[path[-1]] = value


class GoalParameter:
    """A numeric parameter, or an index into explicit alternatives, for selected goals."""

    def validate(self, intent, variables):
        for spec in variables:
            if spec['kind'] not in {'goal_parameter', 'goal_choice'}:
                continue
            path = spec.get('path', [])
            if not isinstance(path, list) or any(type(key) not in (str, int) for key in path):
                raise PlannerError('DECISION_INVALID', 'path задаётся списком ключей параметров')
            selected = goals(intent, spec)
            if spec['kind'] == 'goal_choice':
                choices = spec.get('choices')
                if (not isinstance(choices, list) or len(choices) < 2 or spec.get('type') != 'int'
                        or spec.get('bounds') != [0, len(choices) - 1]
                        or len({digest(value) for value in choices}) != len(choices)):
                    raise PlannerError('DECISION_INVALID', 'Нужны разные choices, type=int и bounds=[0, len(choices)-1]')
                if not path and any(not isinstance(value, dict) for value in choices):
                    raise PlannerError('DECISION_INVALID', 'Полные параметры действия должны быть объектом')
            for goal in selected:
                try:
                    value = read(goal.parameters, path)
                except (KeyError, IndexError, TypeError) as error:
                    raise PlannerError('DECISION_INVALID', 'Путь параметра отсутствует', goal=goal.name) from error
                if spec['kind'] == 'goal_parameter' and (type(value) not in (int, float) or not math.isfinite(value)):
                    raise PlannerError('DECISION_INVALID', 'Нужен конечный численный параметр', goal=goal.name)
            protected = {identifier for placement in intent.blocks for identifier in placement.goal_map.values()}
            if intent.initial_schedule is not None:
                protected.update(action.goal_id for action in intent.initial_schedule.actions if action.locked)
            if protected & {goal.name for goal in selected}:
                raise PlannerError('LOCKED_PLAN', 'Нельзя изменять параметры защищённых действий')

    def apply(self, intent, spec, value):
        if spec['kind'] == 'goal_choice' and (int(value) != value or not 0 <= int(value) < len(spec['choices'])):
            raise PlannerError('DECISION_INVALID', 'Индекс выбора находится вне choices')
        chosen = spec['choices'][int(value)] if spec['kind'] == 'goal_choice' else value
        for goal in goals(intent, spec):
            if spec.get('path'):
                assign_path(goal.parameters, spec['path'], deepcopy(chosen))
            else:
                goal.parameters = deepcopy(chosen)

    def repaired(self, spec, evaluation, proposed):
        ids = {goal.name for goal in goals(evaluation.schedule, spec)}
        values = [read(action.parameters, spec.get('path', [])) for action in evaluation.schedule.actions if action.goal_id in ids]
        if not values:
            return proposed
        if len({digest(value) for value in values}) != 1:
            raise PlannerError('REPAIRED_DECISION_MISSING', 'Исполнение не сохранило общий параметр группы')
        if spec['kind'] == 'goal_parameter':
            return values[0]
        choices = [digest(choice) for choice in spec['choices']]
        try:
            return choices.index(digest(values[0]))
        except ValueError as error:
            raise PlannerError('REPAIRED_DECISION_OUTSIDE_BOUNDS', 'Исполнение выбрало значение вне choices') from error
