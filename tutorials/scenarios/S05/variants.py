"""Сопоставить время доставки записей при разной длительности первого контакта."""
from planner.client.study import sweep, world_input
from planner.world_source import load_world_project
from planner.errors import PlannerError
from planner.presets.tracking import recording_cycles, set_session_horizon


COMPONENTS = {
    'three': ('Группировка аппаратов, три цикла записи и доставки', {'rounds': 3}),
}


def change(project, value):
    world_input(project).data['transfers'][0]['duration_s'] = value


def score(result):
    plan, execution, delivery = result
    for action in plan.actions:
        print(action.goal_id, action.start_s, action.duration_s, action.resources)
    return dict(finish_s=max(a.start_s + a.duration_s for a in execution.executed_actions),
                transfers=len(delivery['transfers']))


def make_variant(*, rounds=1, first_delivery_deadline_s=None, acquisition_s=None):
    """Повторять запись и приём с теми же аппаратами из world.py."""
    if type(rounds) is not int or rounds < 1:
        raise PlannerError('TRACKING_ROUNDS_INVALID', 'Нужно положительное число циклов', field='rounds', example='S05')
    if acquisition_s is not None:
        if acquisition_s < 0:
            raise PlannerError('TRACKING_ACQUISITION_INVALID', 'Время наведения не может быть отрицательным', field='acquisition_s', example='S05')
        first_delivery_deadline_s = 15. + acquisition_s
    project = load_world_project(__file__)
    world = world_input(project).data
    first = world['transfers'][0]['deadline_s'] if first_delivery_deadline_s is None else first_delivery_deadline_s
    if first <= 0:
        raise PlannerError('TRACKING_DEADLINE_INVALID', 'Срок поступления первой записи должен быть положительным', field='first_delivery_deadline_s', example='S05')
    set_session_horizon(project, world, first + 20. * (rounds-1) + 5.)
    recording_cycles(world, rounds=rounds, first_deadline_s=first)
    return project


if __name__ == '__main__':
    sweep(__file__, change, score, x='contact_s', y='finish_s', values=[2.0, 3.0])
