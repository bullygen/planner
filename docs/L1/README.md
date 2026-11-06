# L1 — выбор параметров опыта

Внешний поиск меняет объявленные переменные, передаёт каждый вариант на
оценивание и сравнивает полученные показатели. `DecisionCodec` переводит
численный вектор в новую задачу; `OuterOptimizer` выполняет поиск и сохраняет
историю. Недопустимый план не получает выдуманную научную оценку.

Вход: `ExperimentIntent`, список `variables`, цели оптимизации, размер
популяции и число поколений. Выход: оценки вариантов и фронт компромиссов.
Режимы общего API — `pareto`, `extrema`, `sensitivity`.

Оптимизация через `MissionPlanner.optimize()` требует каталога расчёта.
CLI и очередь создают его при запуске задания. Из блокнота можно передать
`run_directory` конструктору `MissionPlanner`.

[Общие алгоритмы поиска](optimization/search.md) ·
[Космическая РСДБ](spacecraft/interferometry.md) · [Наземная сеть](antenna/network.md).

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.outer.optimization.nsga](../../src/mission_planner/plugins/outer/optimization/nsga.py) | `validate_budgets`, `assign_path`, `DecisionCodec`, `EvaluationCache`, `CandidateIntents`, `history_front`, `OuterOptimizer` |
| [domain.objectives](../../src/mission_planner/domain/objectives.py) | `objective_units`, `checked_evaluation` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
