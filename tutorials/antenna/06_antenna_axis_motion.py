"""Одна ось: состояние в момент смены цели и управляемое торможение.

Это аналитический пример, не расчёт станции/сети/ПВЗ. Все параметры условные.
Локально: python3 scripts/local_check.py -- .venv/bin/python tutorials/antenna/06_antenna_axis_motion.py
"""

import json

from mission_planner.physics.antenna.antenna_motion import axis_motion
from mission_planner.physics.antenna.antenna_motion import braking_motion
from mission_planner.physics.antenna.antenna_motion import require_axis_limits


def main():
    motion = axis_motion(0., 0., 20., 0., max_speed_deg_s=2., acceleration_deg_s2=1.)
    at_event = motion.state(3.)
    continued = axis_motion(at_event['position_deg'], at_event['velocity_deg_s'], 12., 0.,
                            max_speed_deg_s=2., acceleration_deg_s2=1.)
    stopped = require_axis_limits(braking_motion(at_event['position_deg'], at_event['velocity_deg_s'], 1.), [-180., 540.])
    print(json.dumps({'at_3_seconds': at_event, 'new_target_12_deg': continued.record(),
                      'controlled_stop': stopped.state(stopped.duration_s)}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
