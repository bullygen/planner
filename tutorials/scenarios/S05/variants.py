"""Сопоставить время доставки записей при разной длительности первого контакта."""
from planner.client.study import sweep, world_input


def change(project, value):
    world_input(project).data['transfers'][0]['duration_s'] = value


def score(result):
    return max(a.start_s + a.duration_s for a in result[0].actions)


if __name__ == '__main__':
    sweep(__file__, change, score, x='contact_s', y='finish_s', values=[2.0, 3.0])
