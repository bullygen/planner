# Подключение GDS к расписанию

`GdsScheduler` переводит цели и временную сетку в задачу внешней библиотеки
GDS. Физические проверки предоставляет выбранный приборный модуль.
Найденные назначения преобразуются в действия и проверяются общим проверяющим
модулем расписания.

Область `optimization` содержит подключение GDS, счётчики его вызовов,
динамические веса сети и подключение обученной модели к L2.
Счётчики описывают выполненную работу решателя, а не физическое качество опыта.

Версия библиотеки и её возможности проверяются машинными файлами поставки.
В руководстве не требуется вручную сравнивать длинные идентификаторы сборок.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.scheduler.optimization.gds_adapter](../../../src/mission_planner/plugins/scheduler/optimization/gds_adapter.py) | `GdsScheduler` |
| [plugins.scheduler.optimization.statistics](../../../src/mission_planner/plugins/scheduler/optimization/statistics.py) | `SearchCounters`, `sum_gds`, `count_gds`, `unavailable`, `measure_gds`, `measured_search`, `ProblemAudit` |
| [plugins.scheduler.optimization.network_preferences](../../../src/mission_planner/plugins/scheduler/optimization/network_preferences.py) | `install_network_weights` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
