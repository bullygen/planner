# GDS: поиск расписания

Планировщик использует Python-модуль `gds`, предоставляющий C++ решатель.
Постановку задачи, временную сетку и связи формирует `GdsScheduler`.
Приборные модули предоставляют условия допустимости и стоимость переходов.

Приложение обращается к публичному Python API. Исходники внешней библиотеки
находятся в `external/optimization/gds`; подключение внутри приложения —
в `plugins/scheduler/optimization`. Для работы из блокнота обычно достаточно
общих операций `schedule`, `check`, `repair` и `evaluate`.

Решатель сообщает фактические счётчики работы и причины неудачи поиска.
Отсутствие найденного плана в заданном бюджете не является доказательством
физической невозможности программы наблюдений.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.scheduler.optimization.gds_adapter](../../src/mission_planner/plugins/scheduler/optimization/gds_adapter.py) | `GdsScheduler` |
| [plugins.scheduler.optimization.statistics](../../src/mission_planner/plugins/scheduler/optimization/statistics.py) | `SearchCounters`, `sum_gds`, `count_gds`, `unavailable`, `measure_gds`, `measured_search`, `ProblemAudit` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
