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

[Подготовка данных](DATA.md) · [Модель и обучение](MODELS.md) · [Применение](INFERENCE.md)
· [Сравнение и допуск](EVALUATION.md) · [Внешняя архитектура: PPO/Gym](external.md).

Для внешней библиотеки используется `Module(level='L5')`: две функции
обучения и применения получают общий context. Операции `train` и `propose`
сохраняют веса и проверяют предложения через выбранные L2/L3. Отдельная
инструкция объясняет сохранение, продолжение и подключение в блокноте и HTTPS.

## Запуск подготовленного входа из терминала

Сохранённую постановку обучения можно запустить из терминала:

```bash
mission-planner --data-root data scenario training --project my-training --intent generator.json --training-config training.json --attributes parameters.json
```

`generator.json` содержит ваш `ScenarioGeneratorConfig`, `training.json` —
настройки обучения, `parameters.json` — параметры подготовки данных и общий
`compute_budget`. Маршрут без отдельной операции выполняет `dataset`, затем
`train`; это реальные вычисления, а не просмотр конфигурации.
`--training-config` является именем `--workflow-config` для этого маршрута.
При отдельном `--operation train` настройки передаются в `attributes.configuration`.
На рабочей машине такие команды выполняются через `scripts/local_check.py`;
тяжёлое обучение не относится к разрешённым коротким локальным проверкам.
Работа с проектом и очередью описана в [руководстве эксперимента](../experiment/README.md).

## Как устроен код обучения

В [plugins/training](../../src/mission_planner/plugins/training) отделены
общая связь с приложением и конкретная встроенная архитектура.
`core` не определяет устройство сети, признаки прибора или функцию потерь.
`graph_transformer` содержит выбранный встроенный графовый Transformer с
декодером, выбирающим очередную цель. Другие архитектуры подключаются через
внешний L5; их исходники не копируются в эту реализацию.

| Каталог | Что находится внутри |
| --- | --- |
| [core](../../src/mission_planner/plugins/training/core) | Общие операции внешнего `train`/`propose`, проверка и сохранение файлов, продолжение внешнего обучения |
| [graph_transformer/model](../../src/mission_planner/plugins/training/graph_transformer/model) | Сеть, представление задачи графом, паспорт весов и подготовка модели к регистрации |
| [graph_transformer/learning](../../src/mission_planner/plugins/training/graph_transformer/learning) | Обновление весов, функции потерь, оптимизатор и сохранение состояния встроенного обучения |
| [graph_transformer/environment](../../src/mission_planner/plugins/training/graph_transformer/environment) | Наблюдаемое состояние, разрешённые действия, учитель и связь с физическими моделями; признаки антенны и аппарата разделены по доменам |
| [graph_transformer/data](../../src/mission_planner/plugins/training/graph_transformer/data) | Генерация семейств задач, учебные эпизоды, разделение выборок, расчёты L3/L4 для меток и паспорт набора |
| [graph_transformer/metrics](../../src/mission_planner/plugins/training/graph_transformer/metrics) | Измеренные физические и научные показатели, источники меток и записи исполнений; показатели аппарата выделены в `spacecraft` |
| [graph_transformer/evaluation](../../src/mission_planner/plugins/training/graph_transformer/evaluation) | Независимое сравнение с базовым методом, диагностика качества и условия допуска |
| [graph_transformer/inference](../../src/mission_planner/plugins/training/graph_transformer/inference) | Загрузка и применение сети, предложения L1/L2, проверка области применения и форматы запросов |
| [graph_transformer/workflow](../../src/mission_planner/plugins/training/graph_transformer/workflow) | Состав учебного проекта, последовательности операций, сбор новых данных и итоговые отчёты |

JSON-схемы лежат рядом с потребляющей их частью: у данных, модели,
применения и учебного процесса. Тесты повторяют это разделение в
`tests/training`; проверки интерфейса находятся отдельно в `tests/training/ui`.

Раздел `environment` встроенной модели задаёт граф и порядок действий.
Он не является универсальной средой Gym для всех архитектур. Внешний L5
получает собственную среду из своей библиотеки, а физическое исполнение
по-прежнему поручает выбранным L2/L3. Аналогично функции потерь встроенной
сети относятся к `learning`, а физические величины — к `metrics`.

Общие MSB-методы внешнего L5 наследуются операциями встроенного процесса.
Поэтому `MissionPlanner.train` и `MissionPlanner.propose` сохраняют единые
имена, хотя реализации для внешней модели и встроенного Transformer
находятся в разных файлах.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [core.operations](../../src/mission_planner/plugins/training/core/operations.py) | Общие `Train` и `Propose` внешних моделей |
| [graph_transformer.workflow.operations](../../src/mission_planner/plugins/training/graph_transformer/workflow/operations.py) | `GenerateTrainingInstances`, `SolveTeacher`, `PerturbPlans`, `SelectSimulationBatch`, `SimulateTraining`, `RunScienceGenerator`, `BuildDataset`, `Dataset`, `Train`, `RegisterModel` и другие |
| [scenarios.training](../../src/mission_planner/scenarios/training.py) | `prepare_workflow`, `configure_parser`, `workflow`, `demo_intent`, `smoke_training_configuration` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
