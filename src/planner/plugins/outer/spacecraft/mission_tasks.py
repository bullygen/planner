"""MSB: allocate_mission только spacecraft; refine_mission общий для трёх вариантов."""

from planner.domain import MissionAllocation, MissionProgress, ScheduleCandidate
from planner.ports.operation import object_schema
from planner.ports.tasks import project_task


@project_task("allocate_mission", ('experimentintent',), (MissionAllocation,),
    parameters_schema=object_schema({'windows': {'type': 'array'}, 'groups': {'type': ['array', 'null']},
        'objective': {'enum': ['feasibility', 'scientific_value', 'priority', 'urgency']}, 'time_limit_s': {'type': 'number'},
        'node_limit': {'type': 'integer'}, 'max_assignment_pairs': {'type': 'integer'}},
        required=('windows',), error_code='0675_MISSION_ALLOCATION_CONFIG'))
def AllocateMission(context, obj, attributes):
    """Распределить полную программу по окнам, не запуская годовую GDS-матрицу."""
    # windows обязательны; groups и явная цель MILP хранятся в результате.
    from planner.plugins.outer.spacecraft.mission import allocate_mission
    return context.keep(allocate_mission(context.planner.materialize(obj), **attributes))


@project_task("refine_mission", ('missionallocation', 'missionprogress'), (MissionProgress,),
    publication_types=(ScheduleCandidate,))
def RefineMission(context, obj, attributes):
    """Уточнить одно следующее окно, сохраняя причинную историю и неудачи."""
    # Первое окно берёт allocation, продолжение — ещё и последний успешный префикс.
    from planner.plugins.scheduler.mission import refine_next_window
    from planner.runtime.engines.scheduling import scheduler_binding
    value = context.planner.materialize(obj)
    progress = value if isinstance(value, MissionProgress) else None
    allocation = progress.allocation if progress is not None else value
    scheduler, twin, _ = scheduler_binding(context.planner.registry, allocation.intent.snapshot)
    result = refine_next_window(allocation, scheduler, twin, progress=progress)
    # Отдельный ScheduleCandidate можно открыть, редактировать и моделировать
    # теми же существующими операциями; progress хранит его полную версию.
    if result.last_attempt is not None:
        same_schedule = result.schedule is not None and result.schedule.to_dict() == result.last_attempt.to_dict()
        result.last_attempt = context.keep(result.last_attempt.clone())
        if same_schedule:
            result.schedule = result.last_attempt.clone()
    return context.keep(result)


TASKS = (AllocateMission, RefineMission)
