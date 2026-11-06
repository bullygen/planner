# Подготовка обучающих данных

`ScenarioGeneratorConfig` описывает семейства входных задач.
Генерация экземпляров, решение учителем, выбор физических расчётов и сбор
набора выполняются отдельными операциями. Это позволяет сохранять, какие
примеры имеют только структурную проверку, а какие прошли выбранные L3 и L4.

Измеренные состояния и признаки зависят от предметной области.
Общие форматы набора и правила разделения данных остаются общими для аппарата
и антенной сети.

[Признаки аппарата](spacecraft/features.md) · [Признаки антенной сети](antenna/features.md).

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.training.dataset](../../src/mission_planner/plugins/training/dataset.py) | `control_progress`, `physical_identity`, `generate_instances`, `solve_teacher`, `restore_plan`, `perturb_plans`, `select_simulation_batch` |
| [plugins.training.partitions](../../src/mission_planner/plugins/training/partitions.py) | `PartitionIndex`, `partition_index`, `require_training_splits`, `training_rows`, `require_episode_split` |
| [plugins.training.features](../../src/mission_planner/plugins/training/features.py) | `initial_state`, `measured_state` |
| [plugins.training.manifests](../../src/mission_planner/plugins/training/manifests.py) | `selected_engine_profiles`, `source_metadata`, `merge_source_metadata`, `validate_dataset_manifest`, `finalize_manifest`, `validate_dataset_artifacts` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
