# Параметры вращения Земли по наземной РСДБ

Входы: исполненные сетевые сканы, направления источников, координаты станций,
параметры задержек и шума, данные ориентации Земли и планетные эфемериды.
Полная ARIADNA рассчитывает задержки; её повторные вызовы используются для
производных по параметрам вращения Земли.

`EopObservationEngine` формирует измерения. `FisherScienceEngine` выполняет
оценивание с заданной ковариацией и, если он указан, априорным распределением.
При интерпретации результата различайте информацию наблюдений и добавленную
априорную информацию, ранг задачи и ошибки параметров.

Профили: `observation="eop"`, `science="fisher"`.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.science.astrometry.antennaarray](../../../src/mission_planner/plugins/science/astrometry/antennaarray.py) | `EopObservationEngine`, `FisherScienceEngine` |
| [plugins.science.astrometry.ariadna_eop](../../../src/mission_planner/plugins/science/astrometry/ariadna_eop.py) | `AriadnaEopProgram` |
| [physics.statistics.linear_gaussian](../../../src/mission_planner/physics/statistics/linear_gaussian.py) | `gaussian_prior_root`, `root_information`, `whitened_gaussian_estimate`, `linear_gaussian_estimate` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
