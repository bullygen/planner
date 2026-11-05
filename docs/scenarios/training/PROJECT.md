# Состав и версии учебного проекта

`TrainingProject` — отдельный сохраняемый состав конфигураций и результатов.
Он представлен общей MSB-сущностью `DataProduct` с форматом
`planner-training-project-1.0`. Формат, схема и операции чтения принадлежат
`plugins/training/project.py`; предметные классы в `domain` не добавляются.
Один рабочий проект может содержать несколько таких составов и их revisions.

Состав содержит девять ролей из §41 учебного сценария. В каждой роли может быть
несколько ссылок. Пустой список означает, что объект ещё не выбран или этап
ещё не выполнен; наличие состава не подтверждает обучение или допуск модели.

| Роль | Что выбрать |
|---|---|
| `ScenarioGeneratorConfig` | Сохранённую конфигурацию семейств и стадий датасета |
| `TeacherEngineConfig` | Параметры учителя из выбранной версии входа |
| `SimulatorConfig` | Явный JSON модели/исполнения выбранного L3 |
| `L4Config` | Явный JSON генератора наблюдений и научной оценки |
| `DatasetManifest` | Целый объект `DatasetManifest` |
| `TrainingRun` | Целый объект `TrainingRun`, включая исходные параметры обучения |
| `ModelArtifact` | `model-weights` или `model-contract` из TrainingRun/ModelRegistryEntry |
| `BenchmarkRun` | Целый объект `BenchmarkRun` |
| `ModelRegistryEntry` | Целую версию записи реестра с её статусом допуска |

Для полного файлового представления доступны дополнительные роли:
`TrainingConfig` — JSON настроек обучения до запуска,
`PipelineDefinition` — целая сохранённая декларация MSB pipeline,
`RunManifest` — целый паспорт фактически выполненного задания,
`Report` — целый DataProduct готового отчёта. Эти списки необязательны.
Настройки и метрики выбранного TrainingRun также доступны из его собственного
снимка; они не подменяются текущими настройками интерфейса.

Выбирайте **физическую конфигурацию L3/L4**, когда она нужна в соответствующей
роли. `simulation.workers` и `science.enabled` задают выполнение стадий и не
заменяют параметры физических моделей. Пути и смысл физических полей определяет
плагин прибора. SOAP не требуется для состава другого прибора.

## Создание из браузера

Откройте `ScenarioGeneratorConfig` на вкладке «Обучение и модели». При пустом
JSON аргументов `{}` кнопка «Сохранить состав учебного проекта» сохраняет вход
и его `config.teacher`; остальные роли остаются пустыми. Для полного состава
задайте `bindings` в аргументах операции. При выборе готового состава используйте
ту же кнопку и полный новый `bindings`: будет сохранена дочерняя revision.
У каждой ссылки доступны описания `name`, `path`, `artifact_role` и `namespace`.

Ссылка имеет один из видов:

```json
{"name": "saved-generator", "path": ["config", "teacher"]}
```

```json
{"name": "saved-model", "artifact_role": "model-weights"}
```

В роли `SimulatorConfig` можно задать `namespace: "soap"`, чтобы разместить
выбранный JSON в `configs/soap`. Без namespace используется `configs/simulators`.
Новый симулятор может задать своё имя папки: изменение ядра или разбор его
физических полей для этого не нужны.

`path` содержит буквальные ключи словаря и неотрицательные индексы списков.
Без `path` выбирается весь JSON объекта. Формулы и Python по этому пути не
исполняются. Для результатов допустим только целый объект соответствующего
типа; для ModelArtifact — только веса или контракт сохранённого запуска/модели.
Существование файла, размер и SHA-256 проверяются до публикации состава.

## Python и MSB

В примере `source`, `physical_input`, `dataset`, `run`, `entry`, `benchmark` —
уже сохранённые объекты открытого проекта. `physical_input` — DataProduct,
чей плагин явно определяет словари `data.simulator` и `data.science`; названия
этих физических полей не являются общим требованием к приборам.

```python
bindings = {
    "ScenarioGeneratorConfig": [{"name": source.name}],
    "TeacherEngineConfig": [{"name": source.name, "path": ["config", "teacher"]}],
    "SimulatorConfig": [{"name": physical_input.name, "path": ["data", "simulator"]}],
    "L4Config": [{"name": physical_input.name, "path": ["data", "science"]}],
    "DatasetManifest": [{"name": dataset.name}],
    "TrainingRun": [{"name": run.name}],
    "ModelArtifact": [
        {"name": entry.name, "artifact_role": "model-weights"},
        {"name": entry.name, "artifact_role": "model-contract"},
    ],
    "BenchmarkRun": [{"name": benchmark.name}],
    "ModelRegistryEntry": [{"name": entry.name}],
}
composition = planner.run_task(planner.project, task="training_project", bindings=bindings)

from mission_planner.plugins.training.project import read_binding, read_project
manifest = read_project(planner, composition)
teacher_settings = read_binding(planner, composition, "TeacherEngineConfig")
weights_ref = read_binding(planner, composition, "ModelArtifact", index=0)
```

`run_task` — существующая общая MSB-операция. Её журнал содержит выбранные
имена и пути; новая операция ядра для прибора не требуется. `read_binding`
читает архивный JSON, а для файла возвращает ArtifactRef без загрузки весов.
Он не запускает solver, L3/L4 или обучение. Для запуска используйте сохранённые
входы и обычные [операции учебного pipeline](EVALUATION.md).

## Изменение конфигурации

Редактор сохраняет конфигурацию под новым именем через `configure`. Затем
создайте дочерний состав с полным набором ссылок:

```python
from copy import deepcopy

data = source.to_dict()
data["name"] = "generator-v2"
data["config"]["teacher"]["restarts"] = 5
source_v2 = planner.configure(planner.project, entity=data)
updated = deepcopy(bindings)
updated["ScenarioGeneratorConfig"] = [{"name": source_v2.name}]
updated["TeacherEngineConfig"] = [{"name": source_v2.name, "path": ["config", "teacher"]}]
revision = planner.run_task(composition, task="training_project", bindings=updated)
```

Изменение конфигурации меняет MSB fingerprint проекта и SHA-256 `revision_id`
состава. Родительская revision остаётся доступна. Исходные TrainingRun,
DatasetManifest, BenchmarkRun и запись реестра не переписываются.
Старый состав восстанавливается даже после изменения одноимённого объекта
в текущей Python-сессии: ссылка ведёт на зафиксированный JSON, а не на имя.
Повтор одинакового запроса с тем же родителем возвращает тот же состав.

## Хранение и перенос

Рабочий `project.json` хранит DataProduct с метаданными и ссылками. JSON исходных
объектов и manifest сохраняются в `objects/sha256/`; одинаковый источник
нескольких ролей публикуется один раз. Тяжёлые данные сохраняют исходные
ArtifactRef. Веса проверяются потоковым hash и не разбираются как checkpoint.
Большое поле `bindings` может быть вынесено общей системой payload; чтение идёт
через обязательный manifest artifact без загрузки остальных массивов.

Экспортируйте проект вместе с blobs через общий `ProjectStore.export_bundle`.
Импорт под другим именем сохраняет исходный `source_project_id` состава и цепь
родителей; чтение использует хранилище принимающего проекта. Один файл
`project.json` без `objects/sha256/` не является полным переносом.

Публикация результата в MSB выполняется после записи полного manifest. При
ошибке источник и предыдущий состав не меняются; отдельно записанные immutable
blobs могут остаться без ссылки. Это не частично опубликованный TrainingProject.

Выбранную revision можно опубликовать в требуемую §42
[структуру каталогов проекта](PROJECT_FILES.md). Конфигурации записываются как
читаемые JSON, а тяжёлые индексы и веса остаются в CAS. Корневой `project.json`
сохраняет формат MSB из PDF §19.1. Экспорт переносит также пустые каталоги.

## Проверка контракта

`tests/training/test_training_project.py` проверяет девять ролей, буквальные пути,
проверку файлов, дедупликацию источников, новые revisions через MSB configure,
сохранность прежних runs, повтор, ошибку публикации, экспорт/импорт и путь
HTTP → очередь → worker → сохранённый состав. Физические
настройки неизвестного лабораторного прибора представлены готовыми JSON.
Файлы модели в этих проверках — малые заглушки; обучение и физическая точность
ими не подтверждаются. Допуск модели остаётся отдельным
[контрактом реестра](MODEL_REGISTRY.md).
