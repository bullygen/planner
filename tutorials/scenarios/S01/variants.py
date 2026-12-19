"""Увеличить полосу корреляции при той же орбите и программе сканов."""
from planner.client.study import sweep, world_input


def change(project, value):
    model = world_input(project, 'spacecraft')
    model.scenario.config['science']['bands']['GP3']['bandwidth_hz'] = value


def score(result):
    return result[3].metrics['image_nrmse']


if __name__ == '__main__':
    sweep(__file__, change, score, x='bandwidth_hz', y='image_nrmse', values=[500000000.0, 1000000000.0])
