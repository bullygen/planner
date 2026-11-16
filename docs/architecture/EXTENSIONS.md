# Подключить свою модель или действие

Внешняя библиотека сохраняет собственный Python API и физическую модель.
Адаптер переводит входы планировщика в её аргументы, вызывает расчёт и
возвращает ответ с единицами. Например, список команд с временами превращается
во вход симулятора; его телеметрия — в результат L3.

## Вычислительная функция

Определите `calculate(input, context)` в блокноте и объявите `Module`:

```python
from mission_planner.integration import Module, notebook_plugins
from mission_planner.app.manipulator import MissionPlanner

module = Module(name='my_simulator', level='L3', run=calculate,
                scenarios=('my_instrument',), packages=('my-library',))
planner = MissionPlanner(project, plugins=notebook_plugins(module))
```

Укажите имя модуля в профиле своего входа. `scenarios` описывает область
применимости модели, а не готовый порядок эксперимента. `packages` фиксирует
существенные установленные зависимости. `parameters` принимает JSON Schema;
настройки лежат в `scenario.config['module_parameters'][module.name]`.

| Уровень | Вход функции | Как вернуть ответ | Полный пример |
| --- | --- | --- | --- |
| L1 | `ExperimentIntent` | `context.evaluate`, затем `context.front` | [SciPy](../../tutorials/optimization/07_external_optimizer.py) |
| L2 | `ExperimentIntent` | Действия или `context.schedule(actions)` | [Назначение](../../tutorials/optimization/08_external_scheduler.py) |
| L3 | `ScheduleCandidate` | `context.execution(...)` | [MuJoCo](../../tutorials/mechanics/01_mujoco_example.py) |
| L4.generate | `TwinRunResult` | `context.dataset(...)` | [Радиометрия](../../tutorials/antenna/16_external_spectrum.py) |
| L4.infer | `SyntheticDataset` | `context.science(...)` | [Оценка спектра](../../tutorials/antenna/16_external_spectrum.py) |
| L5 | `ExperimentIntent` | `context.checkpoint`, `context.model`; отдельная `predict` | [PPO/Gym](../../tutorials/antenna/15_external_ppo.py) |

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
from mission_planner.integration import plugin
application_plugin = plugin(module)
```

В `pyproject.toml` пакета:

```toml
[project.entry-points."mission_planner.plugins"]
my_simulator = "my_simulator:application_plugin"
```

Установите пакет и его зависимости в интерпретатор приложения и worker,
затем запустите новые процессы. Для локального выбора
`MissionPlanner(project, plugins=(... ,))` использует ровно переданный набор;
`notebook_plugins` объединяет объявленные модули со штатными.

Не копируйте GDS или SOAP в новый плагин. Используйте их внешние API:
[GDS](../external_modules/GDS.md), [SoapAdapter](../external_modules/SOAP.md),
[ARIADNA](../external_modules/ARIADNA.md).

## Собственное предметное действие

[Пример расширения](../../tutorials/antenna/18_plugin_example.py) добавляет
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

## Пользовательский граф

<!-- example: runnable explicit_plugin_pipeline -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import DataProduct, EngineProfile, MissionProject, PipelineDefinition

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
[L1](../L1_optimizer/external.md) · [L2](../L2_scheduler/external.md)
· [L3](../L3_simulator/external.md) · [L4](../L4_science/external.md)
· [L5](../L5_training/external.md).
