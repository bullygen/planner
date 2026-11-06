# Как устроен расчёт

Исходная задача описывается объектом `ExperimentIntent`: в нём находятся
сценарий, цели наблюдений и решения, которые можно менять. `MissionPlanner`
предоставляет общий Python API на основе MSB. Те же операции вызываются
через командную строку и задания из браузера.

| Уровень | Назначение | Основной результат |
| --- | --- | --- |
| L1 | Сравнить варианты параметров | `OptimizationResult` |
| L2 | Разместить действия во времени | `ScheduleCandidate` |
| L3 | Рассчитать исполнение и нарушения | `TwinRunResult` |
| L4 | Сформировать измерения и оценить параметры | `SyntheticDataset`, `ScienceEvaluation` |

`evaluate` объединяет выбранные уровни. Научные расчёты включаются профилем
сценария; при выключенном L4 можно оптимизировать расписание и ресурсы.

[Вызовы из Python](API.md) · [Форматы данных](DATA.md) · [Хранение](STORAGE.md)
· [Предметные области](DOMAINS.md) · [Добавление модулей](EXTENSIONS.md).

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [app.manipulator](../../src/mission_planner/app/manipulator.py) | `DurableJournal`, `Snapshot`, `MissionPlanner` |
| [app.registry](../../src/mission_planner/app/registry.py) | `implementation_manifest`, `engine_spec`, `EngineRegistry`, `default_registry` |
| [scenarios.workflows](../../src/mission_planner/scenarios/workflows.py) | `prepare_planning`, `workflows` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
