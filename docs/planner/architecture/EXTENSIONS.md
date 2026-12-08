# Подключить свою модель или действие

Внешняя библиотека сохраняет собственный Python API и физическую модель.
Адаптер переводит входы планировщика в её аргументы, вызывает расчёт и
возвращает ответ с единицами. Например, список команд с временами превращается
во вход симулятора; его телеметрия — в результат L3.

## Вычислительная функция

Для зарегистрированной операции `OperationDescriptor.presentation` может
содержать title, group, level, docs_ref, tutorial_refs, input_port,
output_port и render_hints. Единицы, frame и time_scale объявляются явно;
отсутствие значения означает «не описано». Подсказка порта не меняет
input_types/result_types или допустимые форматы контракта. Общие виды:
json, table, series, map, orbit, constraint_graph.

Серверный [manifest окружения](../../app/architecture/JOBS.md)
собирает эти сведения и аннотации зарегистрированных типов. Presentation
schema помогает общей форме; проверку MSB и provider predicates она не заменяет.

Определите `calculate(input, context)` в блокноте и объявите `Module`:

```python
from planner.integration import Module, notebook_plugins
from planner import MissionPlanner

module = Module(name='my_simulator', level='L3', run=calculate,
                scenarios=('my_instrument',), packages=('my-library',))
module.use(intent)
project.add_item(intent)
planner = MissionPlanner(project, plugins=notebook_plugins(module))
```

В `scenarios` перечислите типы опыта, в `packages` укажите зависимости. Объявите настройки в JSON Schema `parameters`. Передайте значения при выборе модуля, например `scheduler_module.use(intent, slots_s=[60., 180.], slot_duration_s=60.)`. Метод проверит тип опыта и значения до изменения входа. Настройки остальных модулей сохранятся.

| Уровень | Вход функции | Как вернуть ответ | Полный пример |
| --- | --- | --- | --- |
| L1 | `ExperimentIntent` | `context.evaluate`, затем `context.front` | [SciPy](../../../tutorials/optimization/07_external_optimizer.py) |
| L2 | `ExperimentIntent` | Действия или `context.schedule(actions)` | [Назначение](../../../tutorials/optimization/08_external_scheduler.py) |
| L3 | `ScheduleCandidate` | `context.execution(...)` | [MuJoCo](../../../tutorials/mechanics/01_mujoco_example.py) |
| L4.generate | `TwinRunResult` | `context.dataset(...)` | [Радиометрия](../../../tutorials/antenna/16_external_spectrum.py) |
| L4.infer | `SyntheticDataset` | `context.science(...)` | [Оценка спектра](../../../tutorials/antenna/16_external_spectrum.py) |
| L5 | `ExperimentIntent` | `context.checkpoint`, `context.model`; отдельная `predict` | [PPO/Gym](../../../tutorials/antenna/15_external_ppo.py) |

`context.call_simulator` учитывает вызов физической модели в бюджете,
`context.check()` проверяет запрос остановки. Численные вычисления остаются
в вашей библиотеке. Отсутствующий результат возвращайте неизвестным или
с явной ошибкой, а не успешным ответом с нулями.

L2-предложение проверяется независимо выбранным двойником. В L4 указывайте
модель шума, seed, единицы и область применимости. Внешний L5 сохраняет
свою архитектуру и веса; завершённое обучение не подтверждает пригодность
предложенного им расписания.

## Установить тот же модуль для worker

Функция из памяти блокнота не переносится в отдельный процесс. Для очереди
поместите её в устанавливаемый пакет и экспортируйте `application_plugin`:

```python
from planner.integration import plugin
application_plugin = plugin(module)
```

В `pyproject.toml` пакета:

```toml
[project.entry-points."planner.plugins"]
my_simulator = "my_simulator:application_plugin"
```

Установите пакет и его зависимости в интерпретатор приложения и worker,
затем запустите новые процессы. Для локального выбора
`MissionPlanner(project, plugins=(... ,))` использует ровно переданный набор;
`notebook_plugins` добавляет объявленные модули ко всем установленным расширениям.
Установленный через entry point модуль уже доступен обычному `MissionPlanner`;
повторная регистрация того же ID вызывает `0367_ENGINE_DUPLICATE`.
`ApplicationPlugin.requires_core` задаёт совместимые версии ядра
(по умолчанию `>=0.1,<0.2`); несовместимый пакет отклоняется до создания движков.
Укажите тот же диапазон для `asc-mission-planner` в зависимостях своего пакета.

Если адаптер держит соединение с прибором, процесс симулятора или изменяемый
кэш, объявите `EngineFactory(kind, plugin_id, create)` через
`ApplicationPlugin(engine_factories=(... ,))`. `create(context)` возвращает
новый адаптер с `EngineSpec`; параметры конструктора фиксируются в
`spec.config`. Контекст предоставляет проект, `run_directory`, хранилище,
`check()` для остановки и `invoke(...)` для объявленных MSB-операций.
Не сохраняйте в адаптере `MissionPlanner` или экземпляр другого запуска.
`planner.close()` вызывает `close()` его движков; общая фабрика не означает
общий процесс или кэш. Передача `registry=` создаёт новые фабричные экземпляры;
для настройки передавайте параметры фабрике, а не меняйте её прежний экземпляр.

Не копируйте GDS или SOAP в новый плагин. Используйте их внешние API:
[GDS](../external_modules/GDS.md), [SoapAdapter](../external_modules/SOAP.md),
[ARIADNA](../external_modules/ARIADNA.md).

## Собственное предметное действие

[Пример расширения](../../../tutorials/antenna/18_plugin_example.py) добавляет
среднюю длительность выбранных сканов и отчёт. Это показатель расписания
в секундах; при отсутствии сканов среднего нет. Он не заменяет фактическую
экспозицию и научную чувствительность.

Действие объявляет входы, `PARAMETERS_SCHEMA`, `RESULT_TYPES` и при необходимости
`RESULT_FORMATS`. Регистрация через `ApplicationPlugin(tasks=(... ,))`
включает его в общий каталог операций. Пользователь вызывает
`planner.run_task(obj, task=...)`; отдельные HTTP-маршрут и сценарный исполнитель
не нужны. Прямой `Super` также требует `OperationDescriptor` и собственного
пространства имён. Один контракт проверяет Python, CLI, очередь и worker
до вызова, а после вызова — тип и формат результата.

`OperationDescriptor.resource_requirements` задаёт фиксированные требования
исполнения. Необязательный `requirements_provider(subject, attributes, context)`
возвращает дополнительные конечные JSON-параметры на основе проверенного входа.
Он не выполняет модель и не может ослабить фиксированные значения. Метод
`descriptor.execution_requirements(...)` объединяет их; очередь закрепляет
результат в JobEnvelope, а исполнитель проверяет его повторно. Конкретные
ресурсные политики принадлежат вызывающему контроллеру, не физической модели.
Операция с `capabilities={'standalone_job': True}` требует отдельного задания
и отклоняется проверкой вложенной PipelineDefinition.

Для команды реальному прибору или иной операции с внешним воздействием укажите
`SIDE_EFFECT_CLASS = 'external'` у `ScenarioTask` либо `side_effect_class='external'`
у дескриптора. После прерванного внешнего действия worker требует выяснить
его фактический исход; он не повторяет команду автоматически, в том числе
когда она была вложена в пользовательский граф.

## Проверить свой пакет

В тестах используйте `planner.testing`:

- `assert_operation_contract(..., verify=...)` проверяет нормализацию,
  переносимый результат и вызывает вашу проверку физических величин,
  единиц, допусков и применимости модели.
- `assert_request_rejected(..., code=...)` проверяет точный код отказа и
  отсутствие изменений проекта; `execute=True` проверяет ошибочный выход.
  Для составной операции с сохранением верных промежуточных результатов
  укажите `unchanged=False` и проверьте эти результаты отдельно.
- `assert_factory_isolated(factory, project)` проверяет отдельные экземпляры
  для запусков и независимое освобождение их ресурсов.

Подготовьте короткий содержательный вход и отрицательные случаи: пропущенное
или лишнее поле, неверные тип/единицу, неподдерживаемую возможность и
неполный результат. UNKNOWN может быть правильным исходом такого теста.
Отдельно выполните запрос через очередь из установленного wheel: функция
в памяти тестового процесса не доказывает доступность пакета в worker.

## Пользовательский граф

<!-- example: runnable explicit_plugin_pipeline -->
```python
from planner import MissionPlanner
from planner.domain import DataProduct, EngineProfile, MissionProject, PipelineDefinition

project = MissionProject(name='laboratory')
project.add_item(DataProduct(name='input', format_id='measurements-1.0', data={'flux_jy': 7.}))
planner = MissionPlanner(project, plugins=())
workflow = PipelineDefinition(name='read-measurements', profile=EngineProfile(name='explicit'),
    steps={'values': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}})
result = planner.run_pipeline(workflow, bindings={'input': 'input'})
assert result.data['status'] == 'COMPLETE'
assert result.data['steps']['values']['output']['value'] == {'flux_jy': 7.}
```

В реальном опыте шагами будут выбранные операции и ссылки на их результаты.
`run_pipeline` использует граф MSB, `run_training_pipeline` разрешает также
операции trainer. Ошибки и пропущенные зависимые шаги сохраняются.
Программа опыта принадлежит блокноту или сохранённому графу; плагин содержит
переиспользуемые доменные действия.

Подробности физического подключения:
[L1](../L1_optimizer/external.md), [L2](../L2_scheduler/external.md),
[L3](../L3_simulator/external.md), [L4](../L4_science/external.md),
[L5](../L5_training/external.md).
