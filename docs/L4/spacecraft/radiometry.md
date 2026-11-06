# Радиометрия одиночного телескопа

Входы: исполненные пригодные экспозиции, потоки источников, параметры
приёмников и ковариация измерений. Радиометрическое уравнение определяет шум
по чувствительности, полосе, числу поляризаций и времени накопления.

`RadiometerObservationEngine` формирует измерения потока.
`RadiometerScienceEngine` решает линейную задачу с полной ковариацией.
Приоритет цели не является измерением и не входит вместо физической информации.
Если выбран наземный уровень доступности, учитывается доставка данных.

Показатели завершённости программы доступны отдельным профилем
`single_dish` / `single_dish_completion`; они не являются ошибкой измерения потока.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.science.spacecraft.radiometer](../../../src/mission_planner/plugins/science/spacecraft/radiometer.py) | `RadiometerObservationEngine`, `RadiometerScienceEngine` |
| [plugins.science.spacecraft.radiometer_model](../../../src/mission_planner/plugins/science/spacecraft/radiometer_model.py) | `schema`, `configuration`, `require_memory`, `additive_covariance`, `receiver_values` |
| [physics.instrumentation.radiometry](../../../src/mission_planner/physics/instrumentation/radiometry.py) | `radiometer_sigma` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
