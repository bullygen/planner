"""Применить CPU affinity до импорта NumPy/PyTorch и native providers."""

import os
import runpy
from pathlib import Path


def verify_package_root():
    """A child must use the supervisor's package, even with an inherited PYTHONPATH."""
    actual = Path(__file__).resolve().parents[1]
    expected = os.environ.get('MISSION_PLANNER_EXPECTED_PACKAGE_ROOT')
    if expected is not None and actual != Path(expected).resolve():
        raise RuntimeError('0383_ENVIRONMENT_MISMATCH: Worker imported a different APS package than its supervisor')
    core_expected = os.environ.get('APS_EXPECTED_PLANNER_ROOT')
    if core_expected is not None:
        import planner
        if Path(planner.__file__).resolve().parent != Path(core_expected).resolve():
            raise RuntimeError('0383_ENVIRONMENT_MISMATCH: Worker imported a different planner library than its supervisor')
    return actual


def apply_cpu_allocation(count):
    """Дочерние процессы наследуют выбранный набор CPU; проверок/расчётов здесь нет."""
    if type(count) is not int or count < 1:
        raise ValueError("1028_RESOURCE_CAPS_INVALID: Число CPU должно быть положительным целым")
    if not hasattr(os, 'sched_getaffinity') or not hasattr(os, 'sched_setaffinity'):
        raise RuntimeError("1902_WORKER_AFFINITY_UNAVAILABLE: Управляемое выделение CPU требует Linux affinity API")
    try:
        available = sorted(os.sched_getaffinity(0))
        if count > len(available):
            raise RuntimeError("1026_RESOURCE_CAPACITY_EXCEEDED: Запрошено больше CPU, чем доступно процессу worker")
        os.sched_setaffinity(0, available[:count])
    except OSError as error:
        raise RuntimeError('1902_WORKER_AFFINITY_UNAVAILABLE: Не удалось закрепить выделенные CPU') from error
    return available[:count]


if __name__ == '__main__':
    verify_package_root()
    selected = apply_cpu_allocation(int(os.environ['MISSION_PLANNER_PROCESS_CPUS']))
    print(f'Выделенные CPU: {selected}', flush=True)
    runpy.run_module('aps_app.jobs.run_controller', run_name='__main__')
