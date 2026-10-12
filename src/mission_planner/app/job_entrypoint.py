"""Применить CPU affinity до импорта NumPy/PyTorch и native providers."""

import os
import runpy


def apply_cpu_allocation(count):
    """Дочерние процессы наследуют выбранный набор CPU; проверок/расчётов здесь нет."""
    if type(count) is not int or count < 1:
        raise ValueError("Число CPU должно быть положительным целым")
    if not hasattr(os, 'sched_getaffinity') or not hasattr(os, 'sched_setaffinity'):
        raise RuntimeError("Управляемое выделение CPU требует Linux affinity API")
    available = sorted(os.sched_getaffinity(0))
    if count > len(available):
        raise RuntimeError("Запрошено больше CPU, чем доступно процессу worker")
    os.sched_setaffinity(0, available[:count])
    return available[:count]


if __name__ == '__main__':
    selected = apply_cpu_allocation(int(os.environ['MISSION_PLANNER_PROCESS_CPUS']))
    print(f'Выделенные CPU: {selected}', flush=True)
    runpy.run_module('mission_planner.app.run_controller', run_name='__main__')
