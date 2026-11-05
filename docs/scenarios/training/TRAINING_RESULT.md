# Итоговый JSON обучения

Успешная операция `train` сохраняет в `TrainingRun.artifacts` JSON с ролью
`training-result` и схемой `planner-training-run-result-1.0` из
[Training §52](../../sources/requirements/vision_training.md). Создание отчёта не
регистрирует модель и не меняет её допуск. Без benchmark рекомендация —
`MANUAL_REVIEW`.

## Получить отчёт

В GUI выберите завершённый TrainingRun на вкладке «Обучение и модели».
В параметрах задайте `{}` либо имена сохранённых сравнений:

```json
{"benchmarks": ["имя-benchmark-L1", "имя-benchmark-L2"]}
```

Нажмите «Сформировать итоговый отчёт обучения». Общая очередь выполнит шаг
`training_result`. Откройте результат задания: поле `data` содержит полный
итоговый JSON, `artifacts.report` — immutable файл. Это обычный `DataProduct`;
отдельных маршрутов HTTP и сценарных типов в общем ядре не добавляется.
Конфигурация, запуск и результат проходят через MSB `run_task` и журнал.

В Python:

```python
import json
from pathlib import Path

report = planner.run_task(training_run, task="training_result",
                          benchmarks=[l1_benchmark.name, l2_benchmark.name])
Path("training-result.json").write_text(
    json.dumps(report.data, ensure_ascii=False, indent=2))
```

Для исходного отчёта сразу после обучения:

```python
from mission_planner.plugins.training.storage import by_role, read_json
result = read_json(planner, by_role(training_run, "training-result"))
```

## Поля и источники

| Поле | Источник и смысл |
|---|---|
| `training_run_id`, `dataset_id` | Проверенные ID из ModelContract и DatasetManifest |
| `project_id` | Проект, в котором сформирован этот отчёт; исходный ID сохранён отдельно в `run_metadata.source_project_id`, если известен |
| `pipeline_id` | Hash сохраняемого одношагового определения MSB `train` с именем датасета и конфигурацией; scope — `msb_training_request` |
| `model_contract`, `training_config` | Закреплённый контракт весов и полная конфигурация обучения |
| `checkpoints` | CAS ссылки на выбранные `model-weights` и `training-resume`, если он сохранён |
| `metrics.train`, `metrics.validation` | Метрики эпохи/стадии, выбранной по validation в контракте; число записанных эпох и ссылка на полную историю |
| `metrics.test`, `metrics.ood_test` | Именованные сводки соответствующих splits из явно выбранных benchmark, раздельно по L1/L2 |
| `benchmark` | Проверенные compact evidence, настройки, gates, версии и ссылки на полные результаты; общий baseline ID — `gds`, смысл classical L1 указан в его метриках |
| `simulator_provenance` | Версии выбранных L3/L4 из датасета, схемы, hashes индексов, ссылка на manifest и версии реализации обучения |
| `artifacts` | Именованные ссылки на исходные веса, контракты, manifest и историю; отчёт не ссылается рекурсивно на себя |
| `run_metadata.code_commit` | Исторический Git commit из ModelContract, а не текущая версия машины экспорта |
| `run_metadata.seeds` | Seed обучения; seeds входного набора остаются в DatasetManifest |
| `run_metadata.hardware` | Устройство каждой попытки: CPU architecture/видимые processors/affinity/Torch threads, для CUDA — выбранный GPU и его свойства |
| `run_metadata.started_at`, `finished_at` | UTC начало первой известной попытки и завершение обучения |
| `promotion_recommendation` | `VALIDATED`, `REJECTED` или `MANUAL_REVIEW`; это рекомендация, не изменение реестра |

`training-metrics` хранит полную историю. Отчёт выбирает метрики именно
опубликованного checkpoint, даже если позже выполнялись другие эпохи.
Test/OOD результаты не выводятся из train/validation loss. Если метрик нет,
ставится `status: not_recorded`, а не нулевая ошибка или идеальный успех.

Runtime context записывается в resume checkpoint. При продолжении сохраняется
первое начало и добавляется аппаратная конфигурация новой попытки. Если старый
checkpoint не содержит времени начала, оно остаётся `null`. Видимое число CPU
и affinity описывают окружение процесса, а не обещание доступной доли CPU:
пределы задания определяются [вычислительным бюджетом](../../deployment/COMPUTE_BUDGETS.md).

У архивного TrainingRun без runtime context `pipeline_id`, даты и аппаратные
данные могут быть неизвестны. Это отражено через `null`, `{}` и `availability`.
Экспортёр не заменяет их своим временем, оборудованием или Git commit.
Версии в `simulator_provenance` описывают выбранные в датасете профили; фактические
L3/L4 outcomes и файлы отдельных опытов остаются в evaluation provenance.

## Benchmark и рекомендация

Новый benchmark L1/L2 сохраняет `benchmark-summary`: небольшой immutable JSON
с теми же metrics/configuration/versions/model/dataset, что полный результат,
и ссылкой на него. Экспорт сверяет эту сводку с BenchmarkRun и проверяет SHA-256
полного файла потоково. Веса, benchmark records, episodes и телеметрия при этом
не десериализуются. Старый benchmark без такой сводки даёт
`evidence_unavailable`; его числа не становятся подтверждением допуска отчёта.

Текущий ModelContract описывает совместную сеть L1/L2. Общая рекомендация
`VALIDATED` требует оба сохранённых benchmark, текущие версии и все их
согласованные [обязательные gates](ADMISSION.md). Произвольный непустой
словарь с `true` не является полным benchmark. Провал проверенных актуальных gates даёт `REJECTED`.
Отсутствующее или устаревшее evidence даёт `MANUAL_REVIEW`, если нет уже
подтверждённого отказа. Причины перечислены в `recommendation_reasons`.
Отчёт не вводит собственных порогов качества, scalar rewards или физических
приближений: он использует результаты заданных benchmark gates.

Чужие веса/dataset, изменённые метрики, повреждённый файл и повтор роли
benchmark отклоняются. Даже `VALIDATED` в отчёте не вызывает `promote_model`,
не меняет EngineProfile и не включает learned engine. Отдельный допуск по
ролям и явное действие администратора описаны в [реестре моделей](MODEL_REGISTRY.md).

## Проверка контракта

`tests/training/test_training_result.py` проверяет producer/schema, выбранную эпоху,
null вместо отсутствующих измерений, resume metadata, публикацию из `train`,
benchmark identity/hash/gates, MSB task, перенос проекта и HTTP/worker путь.
Данные и свойства GPU в этих проверках подставные; обучение, benchmark поиска
и физические модели не выполняются. Наличие корректного отчёта не означает
научную приёмку модели или приёмку вычислительного сервера.
