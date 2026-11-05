# Паспорт обучающего датасета

`build_dataset` создаёт `DatasetManifest` и immutable JSON artifact с ролью
`dataset-manifest`. `merge_datasets` создаёт новую версию с обоими родительскими
ID. В GUI выберите датасет на вкладке «Обучение и модели»: полный паспорт
находится в JSON результата, поле `manifest`. В Python — `dataset.manifest`;
для проверки используйте `plugins.training.manifests.validate_dataset_manifest`.

Формат соответствует [Training §43](../../sources/requirements/vision_training.md):
`planner-dataset-manifest-1.0`. Схема входит в установленный пакет:
`plugins/training/schemas/dataset-manifest-1.0.json`.

## Поля

| Поле | Что сохраняется |
|---|---|
| `schema_version` | Версия формата manifest |
| `dataset_id` | SHA-256 всего JSON без самого поля `dataset_id` |
| `created_at` | Время первой публикации этой версии, ISO 8601 с часовым поясом; producer пишет UTC |
| `instance_count` | Все записи исходного instances index, включая задачи без teacher plans |
| `episode_count` | Число сохранённых episodes |
| `expensive_rollout_count` | Число episodes с полученным исходом L3; `false` считается, `null` не считается |
| `sources` | Число episodes по генераторам teacher/on-policy plans |
| `splits` | Число episodes в `train`, `validation`, `test`, `ood_test` |
| `head_label_sources` | Источник, уровень, fidelity и число доступных меток каждой головы по splits; [правила](LABELS.md) |
| `feature_schema`, `action_schema` | Схемы графа и действий; текущие значения — `planning-graph-1.2`, `goal-order-1.0` |
| `domain_versions` | Версии scenario/graph и content versions constraint/resource models; списки сохраняют разные версии при объединении |
| `simulators` | Выбранные в сохранённых входах движки L3 |
| `l4_generators` | Выбранные observation/science движки L4 |
| `random_seeds` | Seeds сохранённых teacher/on-policy episodes |
| `sampling_policy` | Сохранённые настройки отбора; у объединения — политики base/delta |
| `statistics` | Нормировка признаков/целей, measured counts по splits, число prefixes/pairs/labels/native calls |
| `validation_graph_size` | Наблюдавшиеся min/max размеров уникальных validation-графов по сценариям; отдельно от train-нормировки |
| `hashes` | SHA-256 индексов instances, episodes, prefixes и ranking pairs |

Дополнительные поля сохраняют `family_splits`, определения и единицы objectives,
словарь типов и ограничений, поддерживаемые train-сценарии и provenance.
`family_splits` охватывает все исходные задачи, в том числе без episodes;
принадлежность записей проверяется по [контракту разбиения](DATA_PARTITIONS.md).
Формат последовательностей и их связь с источниками описаны в [EPISODES.md](EPISODES.md).
`statistics` содержит те же значения нормировки и счётчиков, что соответствующие
поля верхнего уровня, которыми пользуется trainer; валидатор запрещает расхождения.
Статический graph входит в train-нормировку один раз, независимо от restarts.

Диапазоны validation предназначены для [OOD-проверки размеров](INFERENCE.md#размер-графа-и-validation).
Отсутствие поля у старого артефакта означает неизвестную область и fallback,
а не разрешение произвольного размера.

## Версии и достоверность

При создании instance `generate_training_instances` сохраняет `engine_profiles`:
паспорт каждого выбранного L3/L4 из registry. Здесь фиксируются ID, версия
реализации, hash её файлов/зависимостей и версия программного контракта.
Отсутствующий в профиле необязательный L4 не добавляется искусственно.
Канонический [planning instance](INSTANCES.md) также сохраняет L2/L3 model bindings
и паспорт учебного адаптера; builder проверяет согласованность этих полей.

Builder manifest читает эти сохранённые паспорта потоком. Он не подставляет
версии из текущей установки вместо исторических данных и не перечисляет
посторонние установленные плагины. Одинаковые реализации объединяются с
перечнем сценариев/splits; разные версии сохраняются раздельно, в том числе
после aggregation. Проверяется соответствие ID и сценария профилю instance.

У каждой такой записи стоит `selection: configured`: это **выбранный движок**.
Запись сама по себе не доказывает запуск L3 или L4. Фактический результат,
seed, uncertainty и файлы выполнения остаются в episode/evaluation provenance;
полнота этого отдельного контракта проверяется по §44. Значение
`full_native_calls=0` не заменяется числом запланированных rollout.

Входы без сохранённых версий дают `DATASET_SOURCE_METADATA_MISSING` до сборки
episodes. Их нужно пересоздать на вычислительном сервере. Программа не изменяет
старые артефакты и не приписывает им версии текущей установки.

## Повтор и проверка

Внутри каталога run хранится `dataset-manifests/<content-key>.json`. Повтор с тем
же содержимым сохраняет первую дату и `dataset_id`; изменение входов, статистики
или версий создаёт новый паспорт. Новый независимый run может опубликовать новую
версию с новым временем. Общие blobs продолжают переиспользоваться по hash.

Перед обучением и aggregation проверяются schema, конечность JSON, календарная
дата с часовым поясом, ID, согласованность счётчиков и соответствие hashes
индексов ссылкам объекта. При чтении blobs хранилище отдельно проверяет их
размер и фактический SHA-256. Регистрация модели также проверяет полный
сохранённый DatasetManifest, прежде чем публиковать запись реестра.

`tests/training/test_dataset_manifest.py` проверяет настоящий builder/merge/MSB/CAS на
нескольких заранее заданных записях с подставным построением episode. Проверены
поля, null/false, train-only статистика, исходные задачи без plans, разные версии,
повтор, перенос проекта и отказы при повреждении. Генератор задач, solver,
физические модели и обучение не запускаются. Эти проверки удостоверяют формат
и сохранение данных, а не качество обучающего набора.
