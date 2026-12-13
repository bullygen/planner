"""Проекция одного общего расписания в программы его физических исполнителей."""

from copy import deepcopy
from datetime import datetime

from planner.domain import Action, ExperimentIntent, ScheduleCandidate
from planner.errors import PlannerError
from planner.storage.local_project_store import digest

SYSTEM_SCENARIO = "composed-system"


def validate_system_goals(scenario, goals):
    """Изменение участников или целей требует новой проекции в физические модели."""
    if scenario.config.get("system_goals_hash") != digest(goals.to_dict()):
        raise PlannerError(
            "SYSTEM_GOALS_CHANGED",
            "Цели общей программы изменены; обновите состав и заново подготовьте программу",
        )


def model_programs(scenario):
    """Прочитать закреплённые программы; ручная правка вложенной физики требует пересборки."""
    config = scenario.to_dict()["config"]
    records = config.get("system_programs")
    if not isinstance(records, dict) or not records or config.get("system_programs_hash") != digest(records):
        raise PlannerError("SYSTEM_PROGRAMS_CHANGED", "Состав расчётных программ изменён или отсутствует")
    result = {}
    for name, record in records.items():
        native = ExperimentIntent.from_dict(record["intent"])
        if native.scenario.scenario == SYSTEM_SCENARIO:
            raise PlannerError("SYSTEM_PROGRAM_RECURSION", "Вложенный координатор не объявлен этим маршрутом")
        if (
            datetime.fromisoformat(native.scenario.epoch_utc) != datetime.fromisoformat(scenario.epoch_utc)
            or native.scenario.horizon_s != scenario.horizon_s
            or native.scenario.time_quantum_s != scenario.time_quantum_s
        ):
            raise PlannerError(
                "SYSTEM_PROGRAM_CLOCK_MISMATCH", "Программы должны иметь общую эпоху, горизонт и сетку"
            )
        result[name] = (native, deepcopy({**record["observation_goals"], **record.get('transfer_goals', {}), **record.get('support_goals', {})}))
    return result


def transfer_program(scenario):
    """Прочитать неизменённые физические связи общей программы."""
    links = scenario.config.get('system_transfers', {})
    expected = {key for record in scenario.config.get('system_programs', {}).values()
                for key in record.get('transfer_goals', {})}
    if (set(links) != expected or
            'system_transfers' in scenario.config and scenario.config.get('system_transfers_hash') != digest(links)):
        raise PlannerError('SYSTEM_TRANSFERS_CHANGED', 'Связи передачи изменились; подготовьте программу заново')
    return deepcopy(links)


def project_schedule(schedule, native, mapping):
    """Одно общее начало и длительность передаются всем участникам наблюдения."""
    by_goal = {action.goal_id: action for action in schedule.actions}
    goals = {goal.name: goal for goal in native.goals.get_items()}
    actions = []
    reverse = {}
    for observation, names in mapping.items():
        if len(names) != 1 or names[0] not in goals:
            raise PlannerError(
                "SYSTEM_PROGRAM_PROJECTION", "Нужно одно нативное действие на общее наблюдение"
            )
        name = names[0]
        reverse[name] = observation
        if observation not in by_goal:
            continue
        common, goal = by_goal[observation], goals[name]
        actions.append(
            Action(
                name=name,
                goal_id=name,
                kind=goal.kind,
                target_id=goal.target_id,
                start_s=common.start_s,
                duration_s=common.duration_s,
                resources=list(goal.resources),
                parameters=deepcopy(goal.parameters),
                locked=common.locked,
            )
        )
    return ScheduleCandidate(
        name="projected-" + native.name,
        scenario=native.scenario.clone(),
        goals=native.goals.clone(),
        actions=actions,
    ), reverse
