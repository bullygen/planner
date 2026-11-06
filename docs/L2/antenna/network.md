# Расписание наземной сети

Антенная задача содержит источники, станции и интервалы наблюдений.
Проверяются доступность станций, видимость источника, длительности и переходы.
Предметные правила посещений и показатели участия сети задаются в конфигурации.

`AntennaWindowScheduler` выполняет планирование по окнам. Локальная правка
передаёт границы окна и выбранные цели; сохраняемые действия участвуют
в повторной проверке общего плана.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.scheduler.antenna.antenna_windows](../../../src/mission_planner/plugins/scheduler/antenna/antenna_windows.py) | `AntennaWindowScheduler` |
| [plugins.scheduler.antenna.antenna_callbacks](../../../src/mission_planner/plugins/scheduler/antenna/antenna_callbacks.py) | `scheduler_state_vector`, `install_callbacks` |
| [scenarios.antenna.antennaarray](../../../src/mission_planner/scenarios/antenna/antennaarray.py) | `demo_intent` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
