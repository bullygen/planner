# Подключить свою модель или действие

Адаптер передаёт входы planner в API внешней модели и возвращает результат с единицами. Например, адаптер L3 передаёт симулятору команды и время, затем читает телеметрию.

## Вычислительная функция

В `OperationDescriptor.presentation` укажите название, группу и уровень операции (`title`, `group`, `level`).
Ссылки на руководство и примеры задают `docs_ref` и `tutorial_refs`.
Для портов используйте `input_port` и `output_port`. Укажите единицы, систему координат (`frame`) и шкалу времени (`time_scale`). Пропущенное значение означает «не описано».
В `render_hints` выберите вид результата. Доступны `json`, `table`, `series`, `map`, `orbit` и `constraint_graph`.

Сервер включает эти поля и аннотации типов в описание среды для конструктора. При вызове MSB и расширение проверяют типы и форматы из контракта операции. [Среда выполнения](../../app/architecture/JOBS.md)

Определите `calculate(input, context)` в блокноте и объявите `Module`:

<!-- example: fragment simulator -->
```python
from planner.integration import Module, notebook_plugins
from planner import MissionPlanner

module = Module(name='my_simulator', level='L3', run=calculate,
                domains=('my_instrument',), packages=('my-library',))
module.use(intent)
project.add_item(intent)
planner = MissionPlanner(project, plugins=notebook_plugins(module))
```

В `domains` перечислите типы опыта, в `packages` укажите зависимости. Объявите настройки в JSON Schema `parameters`. Передайте значения при выборе модуля, например `scheduler_module.use(intent, slots_s=[60., 180.], slot_duration_s=60.)`. Метод проверит тип опыта и значения до изменения входа. Настройки остальных модулей сохранятся.

| Уровень | Вход функции | Как вернуть ответ | Полный пример |
| --- | --- | --- | --- |
| L1 | `ExperimentIntent` | `context.evaluate`, затем `context.front` | [SciPy](../../../tutorials/optimization/07_external_optimizer.py) |
| L2 | `ExperimentIntent` | Действия или `context.schedule(actions)` | [Назначение](../../../tutorials/optimization/08_external_scheduler.py) |
| L3 | `ScheduleCandidate` | `context.execution(...)` | [MuJoCo](../../../tutorials/mechanics/01_mujoco_example.py) |
| L4.generate | `TwinRunResult` | `context.dataset(...)` | [Радиометрия](../../../tutorials/antenna/16_external_spectrum.py) |
| L4.infer | `SyntheticDataset` | `context.science(...)` | [Оценка спектра](../../../tutorials/antenna/16_external_spectrum.py) |
| L5 | `ExperimentIntent` | `context.checkpoint`, `context.model`; отдельная `predict` | [PPO/Gym](../../../tutorials/antenna/15_external_ppo.py) |

`context.call_simulator` учитывает вызов физической модели в бюджете. `context.check()` проверяет запрос остановки. Расчёт выполняет ваша библиотека. При отсутствии результата верните статус `UNKNOWN` или ошибку.

Выбранный двойник независимо проверяет расписание L2. В L4 укажите модель шума, начальное значение генератора случайных чисел, единицы и область применимости. Внешний L5 сохраняет архитектуру и веса. Предложенное им расписание проверяйте после обучения.

## Управлять поиском L1 из скрипта

[Пример R08](../../../tutorials/optimization/09_antenna_study.py) сравнивает время успокоения антенн. Запустите команды из корня проекта. Сначала получите все точки без L1. Затем разрешите L1 проверить варианты от большего времени к меньшему до первого успеха. Последняя команда выберет наибольший запас времени на поворот.

```bash
python tutorials/optimization/09_antenna_study.py --output r08
python tutorials/optimization/09_antenna_study.py --output r08 --algorithm descending
python tutorials/optimization/09_antenna_study.py --output r08 --algorithm all --metric margin
```

В `experiment` измените каталог и длительность сканов L2, время успокоения L3 или SEFD приёмника L4. В `CASES` перечислите варианты. Каждый элемент `variables` читает функция `optimize`. Она может построить целое расписание для ремонта, выбрать станции или задать геометрию по нескольким числам. Вход должен удовлетворять требованиям выбранной модели. Первичное положение сканов ищет GDS.

Для загрузки проб из файла сохраните этот список в `inputs/trials.json` в рабочей папке. Каждая строка задаёт длительность скана L2 в секундах, успокоение привода L3 в секундах и SEFD приёмника L4 в янских.

```json
[
  {"duration_s": 25, "settle_s": 2, "sefd_jy": 2000},
  {"duration_s": 20, "settle_s": 1, "sefd_jy": 1000}
]
```

Выполните `python tutorials/optimization/09_antenna_study.py --cases trials.json --algorithm descending`. При пределе 0,3 Ян L1 отклонит первую пробу с шумом 0,4 Ян. Вторая даст около 0,224 Ян. Проверьте в `r08/report.json` входы `trials[].requested`, сканы `selected` по 20 с и критерий `objectives.settle` со значением 1 с. При `--limit 0.45` поиск остановится после первой пробы. Для серии без L1 уберите `--algorithm descending`.

Чтобы L1 сам предложил новую пробу по измерению L4, выполните `python tutorials/optimization/09_antenna_study.py --cases trials.json --algorithm bandwidth --limit 0.25`. Для первой строки шум превышает предел. Скрипт умножает полосу `bandwidth_hz` на квадрат отношения шума к пределу. После исходных проб L1 проверит первую строку с полосой 2,56 МГц вместо 1 МГц. Проверьте шум 0,25 Ян и выбор сканов по 25 с. На каждую исходную пробу приходится не более одной повторной. Учебная модель допускает непрерывный выбор полосы. Для реального приёмника выберите доступный режим.

Для своей функции оценки объявите критерии с `source='script'`. Задайте имя, метрику, направление и единицу. В физическом варианте оставьте критерии моделей или пустой список. Передайте функцию в `context.evaluate(candidate, score=score)`. Она получит копию расписания, результата L3 и данных L4. Для каждого критерия верните величину Astropy или число с единицей. Например, `{'noise': (0.2, 'Jy')}` даст 200 при цели в мЯн. Для отказа верните `None`. В `context.front` передайте выбранные допустимые оценки без изменений.

Чтобы найти время успокоения ближе всего к 0,6 с, скопируйте урок в `study.py`. Внутри `score` замените строку возврата на `return {metric: (-abs(row['settle_s'] - 0.6), 's')}`. Выполните `python study.py --cases trials.json --algorithm all --limit 0.45`. Обе пробы допустимы. L1 выберет вторую. Время успокоения равно 1 с, значение критерия равно −0,4 с. Для своего алгоритма измените порядок проб и условие остановки в `optimize`. Сохраните индекс выбранной пробы в `best`.

В одном каталоге L1 и `EvaluationCache.for_planner(planner)` используют общие физические оценки. После прерывания запустите скрипт повторно. При изменении входа, кода или зависимостей может потребоваться новый расчёт.

Команда `python study.py --plot-only r08/report.json --case 1 --output detail` покажет первую пробу и сохранит выбор L1. Другой `--limit` или `--metric` запустит обычное сравнение сохранённых проб без вызова L1 и физических моделей.

В отчёте `best` содержит индекс в `trials` от нуля или `null`, если допустимых точек нет. Для `--case` считайте опыты с единицы. В `study.png` зелёные точки прошли проверку, красные превысили предел шума. Справа показан выбранный опыт. `boundary_s` относится только к зафиксированным началам сканов. Функция `verify_boundary` проверяет этот предел и превышение на 1 мс. `transition` показывает первую смену допуска в порядке проб. Пропущенные измерения не подтверждают физический отказ. Шум одиночного приёмника не даёт точности определения координат станций.

Для запуска установленных модулей используйте `EngineFactory`. Фабрика получает один `EngineContext` на проект и запуск. Имя `spec.name` и роль `spec.kind` должны совпадать с объявлением фабрики. Параметры наблюдения и настройки алгоритма хранятся в снимке входа. Для вложенной операции из фабричного движка используйте `context.invoke("simulate", schedule, seed=7)`. У функций, объявленных через API L1–L5, есть собственные методы для соответствующего уровня.

## Установить тот же модуль для worker

Для работы в очереди перенесите функцию из блокнота в пакет и экспортируйте `application_plugin`.

<!-- example: fragment plugin -->
```python
from planner.integration import plugin
application_plugin = plugin(module)
```

Внесите запись в `pyproject.toml` пакета.

```toml
[project.entry-points."planner.plugins"]
my_simulator = "my_simulator:application_plugin"
```

Установите пакет и зависимости в среды Python приложения и исполнителя очереди. Перезапустите оба процесса. Обычный `MissionPlanner` найдёт модуль по записи в `pyproject.toml`. Повторная регистрация вызывает `0367_ENGINE_DUPLICATE`.

Для локального запуска `MissionPlanner(project, plugins=(... ,))` выбирает ровно перечисленные расширения. Функция `notebook_plugins` добавляет ваши модули к установленным расширениям. Задайте одинаковый диапазон версий в `ApplicationPlugin.requires_core` и в зависимости от `asc-mission-planner`. По умолчанию диапазон равен `>=0.1,<0.2`. APS проверит его до создания движков.

Если адаптер держит соединение с прибором, процесс симулятора или изменяемый
кэш, объявите `EngineFactory(kind, plugin_id, create)` через
`ApplicationPlugin(engine_factories=(... ,))`. `create(context)` возвращает
новый адаптер с `EngineSpec`; параметры конструктора фиксируются в
`spec.config`. Контекст предоставляет проект, `run_directory`, хранилище,
`check()` для остановки и `invoke(...)` для объявленных MSB-операций.
Не сохраняйте в адаптере `MissionPlanner` или экземпляр другого запуска.
`planner.close()` закрывает движки этого запуска. При передаче `registry=` фабрика создаёт новые экземпляры с отдельными процессами или кэшем. Передавайте настройки фабрике.

Из нового плагина вызывайте установленную научную библиотеку через её API. [GDS](../external_modules/GDS.md), [SoapAdapter](../external_modules/SOAP.md), [ARIADNA](../external_modules/ARIADNA.md)

## Собственное предметное действие

[Пример расширения](../../../tutorials/antenna/18_plugin_example.py) добавляет
среднюю длительность выбранных сканов и отчёт. Это показатель расписания
в секундах; при отсутствии сканов среднего нет. Он не заменяет фактическую
экспозицию и научную чувствительность.

Объявите функцию через [project_task](../external_modules/MSB.md).
Передайте имя, классы входов и результатов, `parameters_schema` и при необходимости
`result_formats`. Включите функцию в `ApplicationPlugin(tasks=(my_step,))`.
Регистрация в каталоге, права, журнал и повтор используют общий
`planner.run_task(obj, task='имя')`. Параметр `request_validator` задаёт правила
допуска, `limits` закрепляет бюджет и требования к процессу.
Для отдельного глагола MSB задайте `OperationDescriptor` в пространстве имён
поставщика. Идентификатор схемы вычисляется по поставщику, имени действия
и версии контракта.

Встроенные глаголы с общим контекстом сгруппированы в классы
`PlannerOperation`. Словарь `VERBS` сопоставляет имя глагола с описанием.
Методы `_<глагол>_<тип>` объявлены в исходном коде и доступны для анализа MSB.
Для каждого глагола планировщик создаёт отдельный экземпляр и связывает его
с собственным `OperationDescriptor`. Если имя одной операции образует начало
другой, например `edit` и `edit_block`, разместите их в разных группах,
чтобы MSB однозначно распознал суффикс типа. Для самостоятельного глагола
сохраняется объявление через `OPERATION`.

`OperationDescriptor.resource_requirements` задаёт фиксированные требования
исполнения. Необязательный `requirements_provider(subject, attributes, context)`
возвращает дополнительные конечные JSON-параметры на основе проверенного входа.
Он не выполняет модель и не может ослабить фиксированные значения. Метод
`descriptor.execution_requirements(...)` объединяет их; очередь закрепляет
результат в JobEnvelope, а исполнитель проверяет его повторно. Конкретные
ресурсные политики принадлежат вызывающему контроллеру, не физической модели.
Операция с `capabilities={'standalone_job': True}` требует отдельного задания
и отклоняется проверкой вложенной PipelineDefinition.

Для команд прибору и других внешних действий задайте `side_effect_class='external'` в декораторе или дескрипторе. После прерывания выясните фактический исход. Worker не повторяет такую команду автоматически даже внутри схемы вычислений.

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
from planner.domain import DataProduct, MissionProject, PipelineDefinition

project = MissionProject(name='laboratory')
project.add_item(DataProduct(name='input', format_id='measurements-1.0', data={'flux_jy': 7.}))
planner = MissionPlanner(project, plugins=())
workflow = PipelineDefinition(name='read-measurements', steps={'values': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}})
result = planner.run_pipeline(workflow, bindings={'input': 'input'})
assert result.data['status'] == 'COMPLETE'
assert result.data['steps']['values']['output']['value'] == {'flux_jy': 7.}
```

В `run_pipeline` свяжите операции MSB по результатам. Для операций trainer используйте `run_training_pipeline`. Оба сохраняют ошибки и пропуски зависимых шагов. Храните программу в блокноте или схеме, общие действия в плагине.

Подробности физического подключения:
[L1](../L1_optimizer/external.md), [L2](../L2_scheduler/external.md),
[L3](../L3_simulator/external.md), [L4](../L4_science/external.md),
[L5](../L5_training/external.md).

## Выбор модуля в исходниках проекта APS

Установите один и тот же пакет расширения с точкой входа `planner.plugins` в среду локальной библиотеки, сервера APS и исполнителя задания. Для обучения проверьте среду trainer. При переносе проекта Python сохраняет выбор метода и значения параметров. Сам алгоритм и его зависимости поставляет установленный пакет. Функция, зарегистрированная только в памяти ноутбука, в другом процессе недоступна.

В начале `world.py` импортируйте опубликованный объект `Module` из модуля точки входа, например `from scipy_scheduler_example import scheduler_module`. В `make_world` после описания модели S03 и до `return world` добавьте две строки.

1. `intent = world.project.get_item('earth-rotation-session')`
2. `scheduler_module.use(intent, slots_s=[120., 265., 410., 555., 700., 845., 990., 1135.], slot_duration_s=120.)`

В `main.py` оставьте `@experiment('имя')` и одну функцию `run_experiment(planner, project)` с последовательностью `prepare`, `schedule` и последующих вычислений. Установите внешний пакет в окружение запуска. Вызовите `python -I main.py`. Вариант этого проекта можно создать в `variants.py` вызовом `create_project(run_experiment)` из `planner.client.project_inputs`. Измените полученный проект и передайте его в `run_local_experiment(project, run_experiment)` из того же модуля.

Конструктор распознаёт именованные параметры с явными значениями Python, включая списки и словари. Произвольные фабрики моделей, циклы и вычисление параметров пользовательскими функциями остаются за пределами статического разбора. При генерации допустима равнозначная запись с идентификатором в профиле, `training_module` для L5 и значениями в `module_parameters`. Это часть исполняемого Python. Сверяйте выбранные методы, входы и результаты. Поддержка типа задачи модулем ещё не гарантирует, что конкретные данные пригодны для его алгоритма.
