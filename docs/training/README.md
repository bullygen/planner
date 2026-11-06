# Обучение планирующих моделей

Обучение использует задачи планирования, решения, состояния и результаты
выбранных расчётов. Операции подготовки данных и обучения доступны через общий
`MissionPlanner`; маршрут `training` создаёт задания подготовки набора и обучения.

Данные разделяются на обучающую, проверочную, тестовую части и задачи вне
обученного распределения. Происхождение меток и используемые физические модели
сохраняются вместе с набором. Научная метка требует явно подключённого L4.

Обучение, сравнение модели, регистрация и допуск к использованию являются
разными действиями. Успешное завершение обучения само по себе не включает модель
в рабочий планировщик.

[Подготовка данных](DATA.md) · [Модель и обучение](MODELS.md) · [Применение](INFERENCE.md).

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.training.operations](../../src/mission_planner/plugins/training/operations.py) | `GenerateTrainingInstances`, `SolveTeacher`, `PerturbPlans`, `SelectSimulationBatch`, `SimulateTraining`, `RunScienceGenerator`, `BuildDataset`, `Dataset`, `Train`, `RegisterModel` и другие |
| [scenarios.training](../../src/mission_planner/scenarios/training.py) | `prepare_workflow`, `configure_parser`, `workflow`, `demo_intent`, `smoke_training_configuration` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
