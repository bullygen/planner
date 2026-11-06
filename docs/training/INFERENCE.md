# Использование обученной модели

Сохранённая модель загружается через `ModelBundle`. Из её выходов формируются
предложения для планировщика. Для применения учитываются контракт модели,
область входных задач и выбранная политика проверки.

`infer_schedule` связывает модель с построением расписания. Результат должен
сохранять физические условия исходной задачи; предсказание модели не заменяет
проверку ограничений и исполнение выбранным двойником.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.training.inference](../../src/mission_planner/plugins/training/inference.py) | `inference_budget`, `model_call`, `value_preferences`, `decoded_values`, `last_values`, `ModelBundle`, `decode_proposals`, `value_prediction`, `preference_score`, `infer_schedule` |
| [plugins.training.model_artifacts](../../src/mission_planner/plugins/training/model_artifacts.py) | `candidate_from_training`, `resolve_candidate` |
| [plugins.training.runtime](../../src/mission_planner/plugins/training/runtime.py) | `supported_scenarios`, `runtime_scheduler`, `native_calls` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
