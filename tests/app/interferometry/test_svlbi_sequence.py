"""Контракт КРСДБ: causal service/calibration masks, prefix и перенос блоков.

Линейная telemetry fixture ниже проверяет делегирование L4, а не динамику КА.
Native исполнение отдельно проверяется tutorial 14.
"""

from planner.domain import TwinRunResult, DynamicConstraintFeedback


def execution(schedule):
    scientific = 'delay_model' in schedule.scenario.config.get('science', {})
    grid = range(int(schedule.scenario.horizon_s) + 1) if scientific else (0., schedule.scenario.horizon_s)
    rows = [{"table": "ephemeris", "time_s": t, "coord_x": 100000. + t * .1, "coord_y": 200000., "coord_z": 50000.,
             "vel_x": .1, "vel_y": 0., "vel_z": 0.} for t in grid]
    return TwinRunResult(name="fixture", schedule=schedule, success=True, executed_actions=schedule.actions,
        telemetry=rows, telemetry_units={'time_s': 's', **{f'coord_{a}': 'km' for a in 'xyz'},
                                          **{f'vel_{a}': 'km/s' for a in 'xyz'}}, feedback=DynamicConstraintFeedback(name="fixture"))

__test__ = False
