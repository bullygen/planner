# Контракт и реестр моделей

[Обучение](README.md) · [Требования §§33–34](../../sources/requirements/vision_training.md)

Завершение обучения создаёт `TrainingRun`. Операция `register_model` проверяет
его артефакты и успешный сохранённый benchmark, затем создаёт отдельную запись `ModelRegistryEntry` со статусом
`EXPERIMENTAL`. Обучение и регистрация сами по себе не разрешают рабочее
использование модели.

## Что содержит контракт

Контракт `planner-model-contract-1.0` проверяется по поставляемой
[JSON Schema](../../../src/mission_planner/plugins/training/schemas/model-contract-1.0.json)
и межполевым условиям `plugins/training/contracts.py`. Эта схема описывает
реализованную совместную модель `l1_l2_policy_value` с архитектурой
`sparse_graph_transformer_pointer`. Другой тип сети требует собственного
плагина и загрузчика; изменение строки `architecture` не меняет алгоритм.

| Поля | Назначение |
| --- | --- |
| `model_id`, `weights_sha256` | Идентификатор модели и SHA-256 конкретного файла весов |
| `role`, `architecture`, `architecture_parameters`, `parameter_count` | Роль, устройство сети и число параметров |
| `input_schema`, `action_schema`, `domain_versions` | Версии признаков, действий и сценарного контракта |
| `output_heads`, `regression_heads`, `target_normalization` | Именованные выходы и нормировка каждой метрики |
| `head_label_sources` | Фактическое участие каждой головы в обучении выбранного checkpoint, источник меток и число обновлений; [контракт](LABELS.md) |
| `supported_scenarios`, `type_vocabulary`, `constraint_types` | Область применения и известные типы входов |
| `validation_graph_size` | Точная копия validation-диапазонов датасета; регистрация запрещает несовпадение |
| `normalization` | Сохранённые mean/scale/minimum/maximum для node, edge и state |
| `training_dataset_id`, `training_run_id`, `versions` | Точный датасет, конфигурация запуска и происхождение кода/зависимостей |
| `inference_modes` | Три допустимых режима: teacher_assist, neural_proposal_gds_repair, neural_guided_search; [настройки и внешний L3](TRAINING.md) |
| `trained_stages`, `checkpoint_selection` | Выполненные стадии и checkpoint, выбранный на validation последней стадии |
| `simulator_requirements` | Выбранные в train instances симуляторы, версии адаптеров и digest реализации |
| `hard_constraints_external`, `final_validation_required`, `ood_policy` | Обязательные внешние ограничения, финальная проверка и fallback в GDS |

Для этой сети `output_heads` содержит `policy`, `p_structural_feasible`,
`p_simulation_success` и затем каждую регрессионную метрику. Две вероятности
разделяют структурную допустимость и исполнение L3; они не заменяют проверки.
Текущие схемы входа — `planning-graph-1.2` и `goal-order-1.0`.

Один датасет может использовать несколько twin. Поэтому требования симуляторов
представлены списком `simulator_requirements.engines`; каждая запись содержит
`simulator`, `adapter_min_version`, `implementation_digest`, `scenarios`.
Список строится по выбранным профилям **train split**, без запуска симуляторов.
Наличие другого twin в установленном реестре не делает его обязательным.
Это паспорт выбранных адаптеров; рабочий допуск дополнительно сравнивает полное
свидетельство benchmark с текущими версиями, см. [правила допуска](L1_BENCHMARK.md).

Схема и размеры нормировки проверяются до конструирования сети и загрузки
checkpoint. Неполный контракт, нулевая scale, неверные размеры, неконечные
значения, повторённые/несогласованные выходы и отключение внешних проверок
отвергаются. Поля не дополняются догадками: неполный старый артефакт нужно
получить из его достоверного источника заново.

## Регистрация и сохранение

[Итоговый JSON TrainingRun](TRAINING_RESULT.md) публикуется отдельно от реестра.
Его `promotion_recommendation` не меняет состояние модели: требуется явная
операция `promote_model` и сохранённое evidence нужной роли.

Регистрация требует `TrainingRun.state=COMPLETE` и однозначных артефактов
`model-contract`, `model-weights`, `dataset-manifest`, а также аргумент
`benchmark` или `benchmarks`. Сравнение выполняется непосредственно из
TrainingRun, до регистрации. Проверяются:

- полный [DatasetManifest](DATASET_MANIFEST.md): обязательные поля, время, hash и согласованность счётчиков;
- соответствие сохранённого manifest полю `TrainingRun.dataset_manifest` и ID в контракте;
- источники голов и счётчики фактически использованных labels по истории выбранного checkpoint и конфигурации стадий;
- hash содержимого manifest без его собственного `dataset_id`;
- `training_run_id` из конфигурации, ID датасета и версий обучения;
- размер и SHA-256 весов;
- совпадение весов/dataset и текущих версий с каждым benchmark, целостность
  полного результата и compact summary, все критерии допуска выбранных ролей.

Без benchmark, с неуспешными gates, после изменения версий или повреждения
артефактов запись не создаётся. `benchmark` принимает имя/объект BenchmarkRun;
`benchmarks` — список, максимум по одному для L1 и L2. Эти аргументы взаимоисключающие.

В реестр сохраняются эти три артефакта и `model-training-record`: неизменяемая
JSON копия исходного TrainingRun, включающая конфигурацию, seed, метрики,
provenance и ссылки на checkpoint/resume. Реестр не содержит копии tensor в
MSB root и не десериализует веса при регистрации. Проверка форм, типов и
конечности tensor выполняется при [загрузке модели](TRAINING.md).

`versions.application_source` фиксирует Git commit кода приложения и способ
получения версии. Для установки через серверный deploy commit идёт из Git
fetch в builder и установленный wheel; он не берётся из текущего окружения
trainer. `origin=unversioned` означает, что commit неизвестен, а не что
исходники совпали с каким-либо релизом. Версии SOAP adapter/upstream и hashes
внешних данных находятся в полном `versions` контракта; см.
[состав программного паспорта](../../development/PROVENANCE.md).

Артефакт `model-training-evidence` связывает модель с MSB:

- Для серверного job сохраняются CAS ссылки на исходный `RunManifest` и
  завершённый журнал. Проверяются fingerprint TrainingRun, версии и hash
  журнала. Hash проверяется потоком, без загрузки всего журнала в RAM.
  Артефакты читаются и после переноса проекта на другую машину.
- В той же Python-сессии сохраняется журнал до завершённого `train`,
  совпавшего по входному DatasetManifest и конфигурации. Последующие операции
  регистрации не меняют это свидетельство. Поле `seconds` исключено только
  из этой копии журнала запросов: `omitted_run_metadata=["seconds"]`. Замеры
  времени остаются в исходном журнале MSB, а повтор одинаковых запросов и
  результатов не меняет identity модели из-за скорости машины.
- У импортированного TrainingRun без подходящего журнала записывается
  `status=unavailable`. Не создаётся фиктивный worker run или журнал.

Поле `ModelRegistryEntry.provenance.training_evidence` показывает `recorded`
или `unavailable`. Эти статусы описывают наличие истории, а не качество сети.
Регистрация во всех случаях создаёт только `EXPERIMENTAL`; для переноса
достоверной истории экспортируйте целый проект с исходным RunManifest и blobs.

В GUI выберите завершённый TrainingRun на вкладке «Обучение и модели» и
нажмите «Зарегистрировать экспериментальную модель». Контракт и ссылки видны
в созданной записи. Эквивалентный Python-вход для существующего проекта:

```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.storage.local_project_store import ProjectStore

store = ProjectStore("/data")
project = store.open("my-project")
planner = MissionPlanner(project, artifact_store=store,
                         run_directory=store.project_path(project.name) / "tmp" / "registration")
entry = planner.register_model(project.get_item("saved-training-run"),
                               benchmark="saved-successful-benchmark")
assert entry.state == "EXPERIMENTAL"
store.save(project.name, project)
```

## Изменение допуска

`promote_model` создаёт новую версию записи, сохраняя исходную:

| Исходный статус | Разрешённые новые статусы |
| --- | --- |
| `EXPERIMENTAL` | `VALIDATED`, `REJECTED` |
| `VALIDATED` | `PRODUCTION`, `RETIRED`, `REJECTED` |
| `PRODUCTION` | `RETIRED` |
| `RETIRED`, `REJECTED` | Переходов нет |

Для `VALIDATED` и `PRODUCTION` нужны сохранённые BenchmarkRun с пройденными
критериями, совпадающими весами, датасетом, конфигурацией и версиями.
Обязателен полный [контракт критериев и compact evidence](ADMISSION.md):
произвольный словарь gates с `true` не разрешает переход.
Допуски L1 и L2 независимы. В GUI действие «Изменить допуск модели» доступно
администратору; в Python используется та же операция:

```python
validated = planner.promote_model(entry, state="VALIDATED", benchmark="saved-benchmark")
production = planner.promote_model(validated, state="PRODUCTION", benchmark="saved-benchmark")
```

Наличие небольшого тестового checkpoint или успешной загрузки не подтверждает
качество модели. Для научного применения нужен [benchmark](BENCHMARK_REPORT.md)
на требуемой области задач.

## Проверяемые границы

`test_training_registration.py` проверяет отсутствие записи при пропущенном,
неуспешном, повреждённом или несовпадающем benchmark, независимость ролей,
подготовку кандидата без регистрации и сбор учебных планов из TrainingRun.
Полный DAG и replay проверены `test_training_workflow_contract.py` с
заданными весами и исходами; это не обучение или научная приёмка.

`tests/training/test_model_contract.py` проверяет producer контракта, отказы регистрации,
повторное открытие реестра, сохранение TrainingRun и явные переходы статусов.
`tests/training/test_model_loading.py` проверяет порядок проверки метаданных,
размер/тип/конечность tensor, бюджет и равенство выходов маленькой сети.
Оптимизатор обучения и физические модели в этих проверках не запускаются.

`tests/training/test_training_provenance.py` проверяет MSB журнал, связь с worker run,
повторную регистрацию, повреждение evidence и перенос проекта. В этих
проверках trainer заменён выдачей маленького fixture: реальное обучение не
происходит. `tests/test_source_version.py` проверяет Git и паспорта сборки,
а `tests/test_deployment.py` — передачу revision и отказ обновления при
несовпадении. Эти проверки не подтверждают воспроизведение научного обучения
или установку на целевом сервере.
