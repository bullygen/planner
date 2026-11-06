# Общие алгоритмы многокритериального поиска

`DecisionCodec` переводит параметры поиска в самостоятельную задачу.
`OuterOptimizer` использует алгоритмы NSGA из pymoo и вызывает оценивание
каждого варианта. Повторно используется только оценка той же задачи и тех же
существенных входов.

Переменные целочисленного выбора и разные значения, задающие одинаковый
порядок пачек, приводятся к одному представлению. После L2 учитываются
фактически полученные решения. Недопустимые варианты сохраняют свой статус.

Общие алгоритмы находятся в области `optimization`. Физический смысл
предметных переменных задают модули аппарата, антенной сети и сценариев.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.outer.optimization.nsga](../../../src/mission_planner/plugins/outer/optimization/nsga.py) | `validate_budgets`, `assign_path`, `DecisionCodec`, `EvaluationCache`, `CandidateIntents`, `history_front`, `OuterOptimizer` |
| [plugins.outer.optimization.learned](../../../src/mission_planner/plugins/outer/optimization/learned.py) | `outer_search_contract`, `validate_learned_configuration`, `LearnedOuterOptimizer` |
| [plugins.outer.optimization.learned_selection](../../../src/mission_planner/plugins/outer/optimization/learned_selection.py) | `preference_vector`, `rank_predictions`, `screen_candidates` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
