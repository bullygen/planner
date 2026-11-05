# Файлы учебного проекта

Сначала [сохраните состав TrainingProject](PROJECT.md), выбрав конфигурации и
результаты. Затем в браузере выберите полученный состав и нажмите «Создать
файловую структуру проекта» с аргументами `{}`. Это запись уже готовых данных;
построение датасета, обучение и физические расчёты не запускаются.

В Python используется тот же зарегистрированный шаг:

```python
files = planner.run_task(composition, task="training_project_files")
store = planner.artifact_store
store.save(planner.project.name, planner.project)
root = store.project_path(planner.project.name)
print(root / files.data["manifest_path"])
```

При выполнении через HTTP/worker корневой MSB-проект сохраняется автоматически.
В Python `store.save` закрепляет добавленный результат в `project.json`.
Вызов работает только с выбранной immutable revision состава и её CAS-снимками.

## Структура на диске

Корень — `ProjectStore.project_path(project_id)`, обычно
`/data/projects/<project_id>/`. `project.json` остаётся сериализацией
`MissionProject` из PDF §19.1. Все составы одного рабочего проекта используют
это общее хранилище; отдельный JSON-формат вместо MSB-корня не вводится.

```text
<project_id>/
  project.json
  configs/
    scenario_generators/<hash>.json
    teachers/<hash>.json
    soap/<hash>.json
    simulators/
    science/<hash>.json
    training/<hash>.json
    training_projects/<layout_id>.json
  pipelines/
    <hash>.json
    requests/<source_hash>.json
  datasets/<dataset_id>/
    manifest.json
    instances/index.ref.json
    episodes/index.ref.json
    prefix_index/index.ref.json
    ranking_pairs/index.ref.json
    artifacts/references.json
  runs/
    dataset-generation/<source_hash>/manifest.json
    training/<source_hash>/run.ref.json
    benchmark/<source_hash>/run.ref.json
  models/
    experimental/<source_hash>/entry.json
    validated/<source_hash>/entry.json
    production/<source_hash>/entry.json
  reports/<source_hash>/
    report.ref.json
  objects/sha256/<prefix>/<hash>
  tmp/
```

Основные каталоги создаются и для начального состава без датасета или модели.
Файлы появляются только для выбранных объектов. Например, пустая
`models/production` означает отсутствие выбранной production-модели.
Сохранённые `REJECTED`/`RETIRED` размещаются в одноимённых дополнительных папках.

| Источник в составе | Содержимое файлов |
|---|---|
| ScenarioGeneratorConfig, TeacherEngineConfig | Выбранный JSON без изменения значений |
| SimulatorConfig | Выбранный JSON в `configs/<namespace>`; `soap` задаётся явно |
| L4Config | JSON в `configs/science` |
| TrainingConfig, TrainingRun.config | JSON в `configs/training`; одинаковые настройки дедуплицируются |
| PipelineDefinition | Буквальный `steps` для MSB pipeline |
| TrainingRun.provenance.training_result_context.pipeline | Сохранённый pipeline обучения, если он записан |
| RunManifest | Полный паспорт в соответствующей группе `runs`, исходный worker request в `pipelines/requests`, ссылки на журнал и другие artifacts |
| DatasetManifest | Проверенный manifest и отдельные ссылки на четыре индекса |
| TrainingRun, BenchmarkRun | Ссылки на точные версии результатов; в reports — ссылка на их metrics |
| ModelRegistryEntry, ModelArtifact | Снимок записи и `model-weights.ref.json` / `model-contract.ref.json` |
| Report | Ссылка на `data` выбранного DataProduct |

`RunManifest` группируется по реально записанной операции: стадии построения
датасета — `dataset-generation`, `train` — `training`, `benchmark` — `benchmark`.
Другие операции попадают в `runs/other`. Время исполнения, журнал и passport
не создаются из одного лишь DatasetManifest: для них выберите настоящий
RunManifest в составе. Worker request и MSB DAG имеют разные форматы и
сохраняются отдельно.

Для SOAP используйте такую ссылку на существующий JSON:

```json
{
  "SimulatorConfig": [
    {"name": "physical-input", "path": ["data", "soap"], "namespace": "soap"}
  ]
}
```

Путь `data.soap` в примере должен действительно существовать в вашем объекте.
Программа не угадывает SOAP по полям конфигурации. Для другого симулятора
допустим свой namespace из строчных латинских букв, цифр, `_` и `-`.
Пути с `/`, `..` и имена служебных групп конфигураций запрещены.

## Ссылки, проверка и память

`index.ref.json` и файлы весов содержат обычный ArtifactRef: путь относительно
корня проекта, SHA-256, размер, media type и роль. Ссылки отчёта содержат
`source_ref` и буквальный `path` внутри архивного JSON. Для JSON артефакта
можно использовать `plugins.training.storage.read_json`; большие JSONL
читаются `iter_records`, а не целиком в память.

Перед публикацией проверяются manifest датасета, соответствие hashes его
индексам, существование и потоковые hashes выбранных файлов. Индексы не
распаковываются в сотни тысяч отдельных файлов; содержимое всех episodes не
загружается. Веса не десериализуются и не копируются в каждую папку статуса.
Чтение полной физической телеметрии по вложенным ссылкам выполняется только
потребителем соответствующего результата.

`configs/training_projects/<layout_id>.json` — опись опубликованной структуры.
Она содержит `composition_revision`, список каталогов, SHA-256 и размеры
файлов. `layout_id` — SHA-256 содержания описи без самого поля `layout_id`.
Та же опись доступна через `files.artifacts["manifest"]` в CAS.
Текущий изменяемый `project.json` в эту immutable опись не включается.

## Повтор, сбой и перенос

Подготовка идёт в `tmp`; пути проверяются до записи, запись сериализуется
общим lock проекта. Конфигурации и результаты именуются по содержимому.
Повтор не перезаписывает совпадающие файлы. Изменение конфигурации создаёт
другие файлы и новую опись; прежние версии и папки статусов остаются доступными.
Создание структуры не меняет допуск модели и не запускает promotion.

При несовпадении существующего файла с ожидаемым hash операция завершается
ошибкой `TRAINING_FILES_COLLISION`. Символические ссылки отвергаются. Не
правьте эти версии вручную: создайте новую конфигурацию через редактор, затем
новую revision состава.

Опись в `configs/training_projects` публикуется последней. Сбой в середине
commit может оставить отдельные полные immutable файлы и CAS-копию описи,
но не её конечный файл и не завершённый MSB-результат публикации.
Повтор сверяет и использует эти файлы. Staging очищается при обычной ошибке или
кооперативной отмене; после аварийного завершения процесса остатки `tmp`
не входят в backup/export.

Для переноса используйте общий экспорт проекта в браузере либо
`ProjectStore.export_bundle`. Он переносит `project.json`, структуру, CAS и
пустые каталоги. Импорт проверяет hashes и разрешает только обычные файлы и
каталоги; symlink/hardlink и выход за корень запрещены. После импорта под новым
именем старые составы и описи сохраняют своё происхождение, а ссылки читаются
относительно нового корня. Копирование только `configs` или `models` без CAS
не является полным переносом.

Реализация — `plugins/training/project_files.py`; общему хранилищу добавлена
только переносимость пустых каталогов. Неизвестный прибор использует те же
роли/ссылки и собственный namespace без нового MSB типа или HTTP-маршрута.

`tests/training/test_training_project_files.py` проверяет структуру, статусы, неизменность,
повтор, повреждённые файлы, квоту, сбой commit, перенос и неизвестный namespace.
`tests/training/test_training_project.py` проверяет путь HTTP → очередь → файловый
результат. Используются готовые малые записи и файлы-заглушки; это не обучение,
измерение пропускной способности или научная приёмка модели.
