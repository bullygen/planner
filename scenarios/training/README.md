# Обучение L1/L2

Установите закреплённые training зависимости из
`external/dependency_manifests/requirements-training-cpu.lock`; серверный образ уже содержит CPU PyTorch.

```bash
python -m scenarios.training --data-root data
```

Runner создаёт отдельные durable jobs: MSB dataset pipeline и обучение.
Сохраняется TrainingRun; регистрация требует отдельного успешного benchmark. Учебный набор — четыре семейства antennaarray,
разделённые на train/validation/test/OOD. Это проверка программного пути с
небольшой сетью; production допуск требует явного promotion.
Полный dataset → train → benchmark → register выполняется через
`plugins.training.pipelines.training_pipeline` либо Python tutorial с
`--benchmark-config benchmark.json`. Пороги задаются до сравнения; малый
учебный набор не гарантирует их прохождения.

Для своего датасета:

```bash
python -m scenarios.training --data-root data --project model-study \
  --intent dataset-generator.json --training-config training.json
```

`dataset-generator.json` — `ScenarioGeneratorConfig.to_dict()`, `training.json`
содержит архитектуру, стадии, optimizer и budgets. При собственном входе
конфигурация обучения обязательна. Только датасет:
`--operation dataset`. Продолжение этапа по сохранённому объекту выполняется
через `mission-planner run`/web, с тем же job checkpoint и immutable dataset.

Модули `training/` отвечают за dataset/graph/network/loss/inference/benchmark;
сценарные признаки разделены в `training/antenna/` и `training/spacecraft/`. Learned plugins L1 и L2
находятся в соответствующих `plugins/outer`/`plugins/scheduler`; физический
ресурсный модуль не становится обязательным для антенного примера обучения.

Подробности архитектуры, losses, OOD, трёх L2 режимов, L1 screening, ансамблей,
dataset aggregation и допуска модели: [TRAINING.md](../../docs/scenarios/training/TRAINING.md).
Python pipeline: [tutorials/training/01_training.py](../../tutorials/training/01_training.py).

Стандартный пример использует `scheduled_time` и `science.enabled=false`.
Он не требует ARIADNA или научных входов. Для научных labels требуется
явный профиль L4 и полный набор его данных; они не включаются автоматически.
Маршрут `dataset → train` объявлен в `scenarios/training.py` через общий
`ScenarioWorkflow`; регистрация модели и benchmark остаются отдельными действиями.
