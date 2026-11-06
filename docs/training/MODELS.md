# Модель и процесс обучения

`PlannerNetwork` получает представление задачи и состояния. Настройки модели,
выходов и стадий обучения передаются явно. `train_model` использует сохранённый
набор данных и конфигурацию обучения.

При чтении результата различайте значения функции потерь, сравнение с базовым
решателем и проверку пригодности получаемых расписаний. Правила допуска модели
проверяют её сохранённый контракт; веса сами по себе не описывают условия применения.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.training.network](../../src/mission_planner/plugins/training/network.py) | `SparseAttentionLayer`, `PlannerNetwork`, `tensor_graph`, `tensor_states` |
| [plugins.training.learning](../../src/mission_planner/plugins/training/learning.py) | `shuffled_records`, `episode_forward`, `episode_loss`, `pair_loss`, `run_epoch`, `train_model` |
| [plugins.training.contracts](../../src/mission_planner/plugins/training/contracts.py) | `validate_model_contract`, `dataset_simulator_requirements`, `build_model_contract` |
| [plugins.training.approval](../../src/mission_planner/plugins/training/approval.py) | `benchmark_role`, `objective_definitions`, `checked_evidence`, `checked_benchmarks`, `production_approval` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
