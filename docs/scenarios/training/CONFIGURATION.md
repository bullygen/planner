# Настройки учебного эксперимента

[Обучение](README.md) · [Состав проекта](PROJECT.md) · [Аудит](../../audit/REQUIREMENTS_AUDIT.md)

## Редактирование и сохранение

Откройте исходный `ScenarioGeneratorConfig` либо `PipelineDefinition` в
редакторе конфигурации. Измените JSON, проверьте показанные отличия и сохраните
новую версию с новым именем. Существующие результаты и их исходные snapshots
останутся связаны со старой версией. Для поля под курсором справа доступны
русское описание, единицы и ссылка на инструкцию.

В `PipelineDefinition.steps` параметры могут находиться непосредственно в
шаге либо в его `attributes`. Справка использует объявленную операцию из
каталога; для `run_task` — выбранный установленный task. Вложенный объект с
известным MSB `type`, например `ExperimentIntent`, получает справку своего
типа и сценария. Поиск ведёт к конкретному шагу, даже если одна операция
встречается несколько раз. Произвольный ключ `operation` в физических данных
не превращает их в шаг pipeline.

Если один аргумент задан и внутри `attributes`, и напрямую в шаге, MSB
использует прямое значение целиком. Редактор отмечает перекрытый аргумент;
поиск ведёт к используемому значению. Вложенные словари автоматически не
объединяются. Для выбора объекта проекта по имени используйте `inspect/get_item`.

Настройки самостоятельной операции можно закрепить в `PipelineDefinition`
до запуска. Пример структуры для сохранения конфигурации обучения:

```json
{
  "steps": {
    "dataset": {
      "operation": "inspect",
      "obj": null,
      "get_item": {"name": "dataset-v1"}
    },
    "training": {
      "operation": "train",
      "obj": "@dataset",
      "configuration": {
        "batch_size": 3,
        "optimizer": {"name": "sgd", "momentum": 0.9},
        "learning_rate": 0.001
      }
    }
  }
}
```

Это фрагмент существующего pipeline: сохраните его остальные обязательные
поля и настройки стадий. Готовое определение полного пути возвращает
`plugins.training.pipelines.training_pipeline`; сохранение JSON не запускает
вычисления и не удостоверяет физическую корректность параметров.

## Все группы §47

Таблица указывает конкретное место настройки и потребителя. Она не объявляет
реализованными отсутствующие алгоритмы из других разделов сценария.

| Требуемая группа | Где редактировать и что исполняет значение | Граница |
| --- | --- | --- |
| Procedural generator | `ScenarioGeneratorConfig.config.generation.families`: `scenario/options` выбирают фабрику плагина; `intent` задаёт готовый вход. `generate_instances` создаёт вход через registry | Фабрика прибора определяется только в plugins/scenarios |
| Диапазоны N, ресурсов и среды | `families[].parameters`: `target=options` до фабрики, `target=config` после; `uniform_integer` либо `uniform` | Смысл N и физических полей задаёт выбранная фабрика/модель, общего имени поля N нет |
| Uncertainty/covariance | `intent.scenario.config.robustness.configuration.parameters/parameter_covariance`, fidelity policy | Модель совместного распределения и единицы — [RANDOMIZATION.md](RANDOMIZATION.md); проектные диапазоны ниже её не заменяют |
| Failure scenarios | `robustness.configuration.fault_strata` и параметры отказов выбранного twin | [Поддерживаемые модели](RANDOMIZATION.md); отсутствующие аппаратные модели нельзя включить произвольным JSON |
| GDS seeds/restarts/hyperparameters | `families.seed`, `config.teacher.restarts/physical_checks`, `intent.scenario.config.gds` и `profile.config.scheduler` | Teacher seed = seed instance + restart. Поле `gds.seed` teacher удаляет, чтобы оно не отменяло независимые повторы; [TEACHERS.md](TEACHERS.md) |
| Sampling mix | `config.selection.sampling_mix`: отдельные квоты dataset/simulation каждого `generator_id` на instance | Отбор по порядку индекса до получения outcomes; ограничения и фактические количества описаны ниже |
| SOAP base JSON | `intent.scenario.config.soap_payload` через обычный типизированный ExperimentIntent/ScenarioSnapshot | [Формат и единицы](../../development/upstream/soap/adapter/PAYLOAD.md); validation не дополняет неизвестные физические параметры |
| Adapter/simulator version policy | `config.generation.version_policy`: `record` либо `pinned`, SHA-256 adapter/engines и необязательный software hash | Политика наследуется учебными стадиями; несовпадение запрещает вызов и использование кэша. Политика не меняет lock поставки |
| Simulator workers | `config.simulation.workers`, либо аргумент `simulate_training.workers`; `diagnostic_every` управляет диагностикой | Общий бюджет задания действует на всех workers; [PARALLEL.md](PARALLEL.md) |
| Network architecture | `train.configuration.architecture`: hidden size, layers, attention heads, feedforward size, dropout; `max_parameters` | [NETWORK.md](NETWORK.md); совместимость размеров и число параметров проверяются до выделения весов |
| Loss weights | `train.configuration.loss_weights` и `continuous_loss_weight` | [OPTIMIZATION.md](OPTIMIZATION.md), коэффициенты не заменяют физический objective vector |
| Batch/optimizer/learning rate | `train.configuration.batch_size/optimizer/learning_rate` | [OPTIMIZATION.md](OPTIMIZATION.md), defaults входят в сохранённый TrainingRun |
| Beam/MCTS | `propose.configuration`, `learned_scheduler.search`, `benchmark.configuration.inference` | Настройки существующего beam: ширина, top-k, лимиты шагов/узлов/expansions. MCTS не установлен; JSON не включает отсутствующий алгоритм |
| Active-learning thresholds | `collect_model_plans.configuration`: priorities, variance thresholds, window/physical boundaries, Pareto HVI, prediction errors, evidence, budgets, search | [Критерии и история отбора](ACTIVE_LEARNING.md); единицы, пороги, масштабы и квоты задаются явно |
| Promotion criteria | `benchmark.configuration`: feasibility, failure/cost/ranking thresholds, confidence, objective tolerances | [BENCHMARK_REPORT.md](BENCHMARK_REPORT.md); задаются до benchmark, регистрация и promotion проверяют полученное evidence |

Поля реализованных механизмов доступны в редакторе и сохраняются с проектом.
Ограничение отсутствующего MCTS и научная приёмка критериев active learning
остаются в соответствующих разделах аудита; политика и квоты ниже не заменяют
эти алгоритмы.

## Sampling mix

Пример `config.selection`:

```json
{
  "max_rollouts": 100,
  "per_instance": 3,
  "sampling_mix": {
    "GDS": {"dataset": 1, "simulation": 1},
    "GDS_RANDOM_RESTART": {"dataset": 3, "simulation": 2},
    "GDS_PERTURBED": {"dataset": 4, "simulation": 1},
    "NEURAL_POLICY": {"dataset": 2, "simulation": 1}
  }
}
```

Числа — пример настройки, не рекомендация объёма эксперимента. Каждая квота
действует отдельно для пары **instance/generator_id**. `dataset` ограничивает
число episodes этого источника, `simulation` — сколько из них выбрать для L3.
Оба значения — неотрицательные целые; `simulation ≤ dataset`. Дополнительно
действуют `per_instance` и общий `max_rollouts`: фактический объём может быть
меньше запрошенного. Неуказанный источник имеет нулевые квоты. Без
`sampling_mix` все исходные планы входят в dataset, а L3 ограничивают прежние
`per_instance/max_rollouts`.

Допустимы все девять `generator_id` из [контракта teacher](TEACHERS.md).
Настройка не создаёт отсутствующий источник: neural/manual/reference планы
должны уже находиться во входном индексе. Отбор идёт в его сохранённом порядке,
без скрытого ранжирования, случайного перемешивания, дублирования недостающих
планов или округления вероятностей. Это верхние квоты, а не гарантия точных
долей источников. Глобальный лимит L3 может закончиться до последних записей.

`select_simulation_batch` сохраняет весь исходный индекс со ссылками и
boolean `include_in_dataset/simulate`; исходные plans остаются в CAS.
`sampling_counts` в provenance выбранного `TeacherPlans` показывает
available/dataset/simulation каждого источника. Счётчики отдельных instances
хранятся во временной SQLite с ограниченным page cache; Python не накапливает
словарь всего набора. Временные файлы удаляются и при исключении.

Отбор происходит **до L3**. Неудачное исполнение выбранного плана остаётся
в dataset. `build_dataset` исключает только заранее невыбранные записи,
включая их prefixes, ranking pairs и вклад в нормировку. Состав конечного
набора записан в `manifest.sources/splits`, политика — в `sampling_policy`.
Изменённые квоты требуют новой версии конфигурации/результата; сами записи
не переписываются.

## Version policy

Поле `config.generation.version_policy` наследуется `TrainingInstances` →
`TeacherPlans` → L3 → L4 → manifest. Оно сохраняется при perturbations,
выборе batch, сборе on-policy планов и переносе проекта. Для уже сохранённых
instances/plans настройка находится в `configuration.version_policy`;
изменение оформляется новой версией через обычный редактор конфигурации.

- `{"mode": "record"}` — значение по умолчанию. Записываются фактические
  паспорта; смена реализации или внешних входов меняет ключ кэша.
- `mode=pinned` — явные разрешённые SHA-256 паспортов. Отсутствующий pin или
  несовпадение останавливает стадию с `PROVENANCE_INPUT_CHANGED` и
  `reason=training_version_policy`, expected/actual в деталях. Это ошибка
  происхождения, а не отрицательная физическая метка и не повод обновить pin.

Структура pinned: `adapters` сопоставляет ID сценария и SHA-256 паспорта
training adapter; `engines` содержит словари `scheduler`, `twin`,
`observation`, `science`, в каждом `plugin_id → SHA-256`. Все используемые
компоненты должны быть перечислены. Необязательный `software_sha256`
дополнительно закрепляет полный `software_manifest`: сборку, lock, Python,
пакеты, registry и объявленные внешние входы. Такая настройка строже
закрепления выбранных моделей и может запрещать перенос в другое окружение.

Получить реальные hashes без запуска solver, L3/L4 или обучения можно из
Python-интерфейса открытого проекта:

```python
from mission_planner.plugins.training.version_policy import capture_policy

policy = capture_policy(
    planner, [intent], teacher_physical_checks=False, pin_software=False
)
# Сохраните policy в config.generation.version_policy выбранного генератора.
```

`intent` — готовая входная задача. Передайте несколько intents для разных
профилей. `teacher_physical_checks` должен совпадать с настройкой teacher;
подготавливается только его паспорт, метод поиска не вызывается. Если
аргумент опущен, helper закрепляет лишь выбранные профилем engines. В
штатной поставке структурный teacher имеет собственный ID
`gds_structure_teacher`, отличный от физического scheduler `gds`.
Полученную структуру можно вставить в GUI и сохранить как конфигурацию
проекта. Для дополнительных исполнителей recovery/assessment добавьте их
паспорта явно; без этого pinned запрещает их использование.

Паспорт включает класс, hashes файлов реализации, EngineSpec либо версию
адаптера и объявленные `provenance_inputs`. Контракт файлов плагина описан
в [EVALUATION.md](EVALUATION.md). `scenario_inputs` исключены из pin версии:
входы каждой физической задачи имеют собственные hashes в provenance.
Политика не удостоверяет, что сторонний плагин объявил все свои зависимости,
и не является научной сертификацией модели.

Проверяются компоненты перед генерацией graph, teacher, L3/L4 и чтением
checkpoint, а также фактические L3/L4 экземпляры вложенных assessment calls.
L4 и builder проверяют происхождение сохранённых labels: новая политика не
делает старый L3 результатом другой версии. Labels/policy и фактические
версии остаются в manifest; обучение по уже готовому dataset не запускает
симулятор заново и отдельно записывает своё окружение. Установка внешних
зависимостей по Git/build lock описана в документации поставки.

## Диапазоны фабрики и физической конфигурации

Пример семейства для плагина, фабрика которого принимает `N` и создаёт
`scenario.config.initial_temperature_k` и `capacity.samples`:

```json
{
  "family_id": "laboratory-train",
  "split": "train",
  "instances": 2,
  "seed": 11,
  "scenario": "laboratory-example",
  "options": {"N": 2},
  "parameters": [
    {"target": "options", "path": ["N"], "distribution": "uniform_integer", "bounds": [2, 3]},
    {"target": "config", "path": ["initial_temperature_k"], "distribution": "uniform", "bounds": [10, 20]},
    {"target": "config", "path": ["capacity", "samples"], "distribution": "uniform_integer", "bounds": [4, 5]}
  ]
}
```

`laboratory-example` — поясняющий контракт пользовательской фабрики, не
встроенный физический сценарий. Для штатного примера антенны число сканов
передаётся аргументом `scan_count`: укажите `options.scan_count` и путь
`["scan_count"]`. Размеры производственного набора и допустимые диапазоны
определяет пользователь; приведённые числа не являются нормой для прибора.

Поле `target` по умолчанию равно `config`, `distribution` — `uniform`.
Вещественное равномерное распределение использует
[NumPy Generator.uniform](https://numpy.org/doc/2.3/reference/random/generated/numpy.random.Generator.uniform.html):
теоретический диапазон `[a,b)`, при равных границах фиксированное значение;
из-за округления floating point возможна верхняя граница. Целочисленный режим
использует [Generator.integers](https://numpy.org/doc/2.3/reference/random/generated/numpy.random.Generator.integers.html)
с `endpoint=True`: все целые от a до b включительно имеют одинаковую вероятность.
Округление вещественной выборки для этого не используется.

Обе integer границы должны быть JSON integer в диапазоне signed int64.
Boolean, строки, дробные integer границы, NaN/Inf и переполненный вещественный
диапазон отклоняются. Путь состоит из ключей словаря и неотрицательных
целочисленных индексов списка и должен указывать на существующий числовой
скаляр. Повторяющиеся или перекрывающиеся пути одного target запрещены.
При готовом `intent` нельзя задавать `target=options`: фабрика не вызывается.

Диапазоны всех семейств проверяются до первой генерации. Пути к `options`
и готовому `intent` также проверяются заранее; путь к `config` результата
фабрики проверяется сразу после получения этого результата. За физическую
допустимость отвечают валидаторы соответствующих моделей. Генератор не
обрезает выборку по скрытым инженерным ограничениям.

Каждой задаче назначается seed из потока семейства. Затем по порядку списка
выбирается один скаляр на каждый параметр; factory options применяются до
создания задачи, config — после. В `sampled_parameters` сохраняются target,
path, bounds, распределение и фактическое значение, а полный конечный intent
сохраняется отдельно. Исходная конфигурация не мутирует. Уже созданный config
задачи меняется на месте: ради нескольких скаляров генератор не создаёт ещё
одну копию всех её физических данных. Повторяемость требует
тех же настроек, seed, версий NumPy и фабрики. Правило запрета пересечения
одинаковых физических задач между splits продолжает действовать.

## Проверка программного контракта

`test_training_generator_parameters.py` использует две буквальные задачи
неизвестного прибора с 2–3 целями. Проверяются получение N фабрикой, ресурсы и
среда, повтор seed, границы integer, недопустимые конфигурации до генерации,
публичное configure/generate/save и перенос проекта. Реальные штатные фабрики,
solver, обучение и SOAP не вызываются.

`pipeline_configuration_help_ui.js` использует каталог приложения: прямые
и вложенные аргументы, две одноимённые операции, типизированные входы, task,
навигация поиска и единицы физического поля. `test_pipeline_configuration.py`
подтверждает приоритет прямых аргументов настоящим сохранённым MSB pipeline
с configure/inspect; научные операции не вызываются. Тематическое свидетельство —
`build/certification/training-settings/final.json`.

Квоты и pins проверены на 18 буквальных plan records, сохранённых episodes и
подставных исполнителях неизвестного прибора: отдельные dataset/L3 квоты,
отказы до вызова и до кэша, сохранение отрицательного исхода, наследование
политики и перенос проекта. Файлы: `test_training_sampling_policy.py`,
`test_training_version_policy.py`; свидетельство —
`build/certification/training-policy/final.json`. Это программные контракты,
не обучение и не native/серверная приёмка.
