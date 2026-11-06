# Антенна: движение и доступность

Модель наземной станции рассчитывает движение осей и проверяет возможность
наблюдать источник. Геометрия горизонта, доступность станции и отказы задаются
отдельно. Недоступность наблюдений и отказ привода имеют разный физический смысл.

`antenna_trace` возвращает данные исполнения; `AntennaTwin` предоставляет
общий интерфейс двойника для планировщика. Модель находится в коде планировщика
в области `antenna`.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.twin.antenna.antennaarray](../../../src/mission_planner/plugins/twin/antenna/antennaarray.py) | `antenna_trace`, `AntennaTwin` |
| [physics.antenna.antenna_motion](../../../src/mission_planner/physics/antenna/antenna_motion.py) | `drive_state_vector`, `AxisMotion`, `axis_motion`, `braking_motion`, `axis_motion_at_duration`, `require_axis_limits` |
| [physics.antenna.antenna_horizon](../../../src/mission_planner/physics/antenna/antenna_horizon.py) | `horizon_mask`, `cap_margin` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
