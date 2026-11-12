# L1 — выбор параметров опыта

Внешний поиск меняет объявленные переменные, передаёт каждый вариант на
оценивание и сравнивает полученные показатели. `DecisionCodec` переводит
численный вектор в новую задачу; `OuterOptimizer` выполняет поиск и сохраняет
историю. Недопустимый план не получает выдуманную научную оценку.

Вход: `ExperimentIntent`, список `variables`, критерии и параметры выбранного
алгоритма. У встроенного поиска это размер популяции и число поколений;
внешний модуль объявляет свои настройки. Выход: оценки и фронт компромиссов.
Общий API различает `pareto`, `extrema`, `sensitivity`; модуль явно указывает
поддерживаемые им режимы.

Оптимизация через `MissionPlanner.optimize()` требует каталога расчёта.
CLI и очередь создают его при запуске задания. Из блокнота можно передать
`run_directory` конструктору `MissionPlanner`.

Если опыт задан общим составом аппаратов, антенн и наблюдений, используйте
`planner.run_task(system, task='optimize_experiment_system', ...)`.
Он изменяет исходную программу и физические входы, затем заново связывает
модели и подготавливает цели каждого варианта. Подготовленные цели не нужно
редактировать вручную. Подробности, выбор результата и пример блокнота —
[поиск по общему составу](optimization/search.md#поиск-по-общему-составу-эксперимента).

[Общие алгоритмы поиска](optimization/search.md) ·
[Внешний оптимизатор SciPy](external.md) ·
[Космическая РСДБ](spacecraft/interferometry.md) · [Наземная сеть](antenna/network.md).

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.outer.optimization.nsga](../../src/mission_planner/plugins/outer/optimization/nsga.py) | `validate_budgets`, `assign_path`, `DecisionCodec`, `EvaluationCache`, `CandidateIntents`, `history_front`, `OuterOptimizer` |
| [domain.objectives](../../src/mission_planner/domain/objectives.py) | `objective_units`, `checked_evaluation` |
| [ports.engines](../../src/mission_planner/ports/engines.py) | `OuterEngine`, `SensitivityEngine` |
| [app.optimization](../../src/mission_planner/app/optimization.py) | `optimizer_contract`, `optimizer_parameters`, `run_optimizer` |
| [domain.optimization](../../src/mission_planner/domain/optimization.py) | `validate_optimization_result` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
