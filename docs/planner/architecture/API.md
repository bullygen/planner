# Собрать опыт в Python

## Две функции одного проекта

В проекте S02 телескоп измеряет спектральную линию. Скопируйте [world.py](../../../tutorials/scenarios/S02/world.py) и [main.py](../../../tutorials/scenarios/S02/main.py) в пустую папку. Для этого опыта нужны [установленная библиотека](../deployment/LIBRARY.md), GDS, SOAP и таблицы модели. Запустите из папки проекта

```sh
python -I main.py
```

В терминале появится путь к сохранённому проекту. При следующем обычном запуске библиотека создаст новый каталог. Для именованного проекта и продолжения обучения см. [S06](../experiment/scenarios/graph_transformer.md).

| Где изменить опыт | Что записать | Как проверить |
| --- | --- | --- |
| `world.py`, функция `make_world()` | Начните с `world = World.draft('radiometer-world', ...)`. Задайте характеристики модели, калибровку и цели. Разместите оборудование через `world.place`, укажите цели и приёмники в `world.observe_goals`. Завершите строкой `return world`. | В S02 найдите `radiometer` на носителе `spacecraft` и три наблюдения. |
| `main.py`, функция `run_experiment(planner, project)` | Импортируйте `experiment` из `planner` и поставьте `@experiment('spectral-line')` над функцией. Получите мир через `project.get_item('radiometer-world')`. Каждому вызову дайте имя и передайте его результат следующему шагу. | До измерений пройдут подготовка, планирование, проверка и исполнение. Функция вернёт проверенный план, исполнение, измерения и оценку. |
| `variants.py`, по желанию | В [скрипте S02](../../../tutorials/scenarios/S02/variants.py) измените список экспозиций в `values`. Функция `change` правит свежий проект, `score` получает результат `run_experiment`. | Запустите `python -I variants.py`. В `study/results.csv` сравните неопределённость амплитуды, число каналов и число выполненных заданий. |

Имя в `@experiment` обозначает вычисления. Имя в `project.get_item` должно совпасть с именем входного объекта. Для обучения можно получить несколько объектов, например мир и `session-families` в [S06](../../../tutorials/scenarios/S06/main.py). Сами данные семейства находятся в `world.additional` внутри `make_world()`.

В `World.draft(..., inputs=...)` словарь `input_files` связывает имя файла с `sha256`, `size_bytes` и `media_type`. Для обычного входного файла библиотека вычислит имя объекта, роль и адрес по содержимому. В `world.input_file` передайте ключ из этого словаря. Сама таблица должна быть доступна в установке при расчёте. Особые роли и сведения об источнике сохраняются в полной записи. В `model_headers` поле `snapshot.goal_reference_fields` принимает имя стандартной схемы `spacecraft` или `svlbi`, а для особой схемы укажите словарь полей ссылок. Сеансы с общими приборами и разными целями показаны в [программе S06](../experiment/scenarios/graph_transformer.md#как-устроено-сравнение).

При импорте `from main import run_experiment` расчёт не стартует. В своём скрипте можно передать в эту функцию уже открытые `MissionPlanner` и `MissionProject`. Для нового локального запуска импортируйте `create_project` и `run_local_experiment` из `planner.client.project_inputs`. Вызовите `project = create_project(run_experiment)`, измените нужный объект MSB и выполните `plan, execution, measurements, estimate = run_local_experiment(project, run_experiment)`. Создавайте свежий проект для каждой точки. Чтобы получить доступ к сохранённым объектам и числовым рядам без повторного запуска, используйте [пример чтения результата](../experiment/scenarios/single_dish.md).

Конструктор восстанавливает связи из явных присваиваний и вызовов. Используйте значения Python, именованные параметры и ссылки на предыдущие результаты. Циклы перебора, ветвления по результатам и собственную аналитику размещайте в отдельном скрипте. [Правила синхронизации с IDE](../../app/architecture/SOURCE.md).

## Рассчитать один скан трёх антенн

Учебная сеть содержит три станции с приводами и каталог из четырёх источников ICRF. Начальная эпоха — 9 октября 2026 года, 00:00 UTC. Углы заданы в градусах, координаты ECEF — в метрах. Нулевые ПВЗ служат учебным допущением. Для измерения ПВЗ используйте каталог, таблицу ориентации Земли и модель ошибок из [опыта S03](../experiment/scenarios/ground_vlbi_eop.md).

<!-- example: runnable explicit_network_api -->
```python
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.presets.antenna import build_antenna_input

intent = build_antenna_input(scan_count=1)
project = MissionProject(name="my-project")
project.add_item(intent)
with MissionPlanner(project) as planner:
    plan = planner.schedule(intent)
    assert plan.status == "FEASIBLE", plan.violations
    execution = planner.simulate(plan)
    assert execution.success
    print([(a.target_id, a.start_s, a.duration_s) for a in execution.executed_actions])
```

Учебная экспозиция длится 25 с. Планировщик выбирает начало на сетке `time_quantum_s`. Экспозиция должна поместиться в сеанс с учётом времени наведения. При `INFEASIBLE` прочитайте `plan.violations`. При `TIMEOUT` проверьте бюджет поиска.

## Связать приборы с общей программой

В `World` выберите объекты из входов моделей. Метод `mount` использует крепление установленного прибора. В `observe` передайте источник, один приёмник или список приёмников и экспозицию. Число без единицы означает секунды. Величина Astropy может использовать другую единицу времени.

Следующий фрагмент использует физический вход S02 с установленным радиометром. Сохраните этот вход и результат `world.build()` в одном проекте.

<!-- example: fixture observation -->
```python
from astropy import units as u
from planner import World

world = World("observing-program", title="Опорное наблюдение", model=intent)
telescope = world.spacecraft()
receiver = world.mount("radiometer", on=telescope)
target = world.source(intent.goals.get_items()[0].target_id)
world.observe(target, with_instrument=receiver, exposure=4 * u.s, name="exposure")
program = world.build()
```

Передайте результат `planner.prepare(program)` в `schedule`. Подготовка связывает мир с моделями. По исполнению `synthesize` строит измерения, а `infer` оценивает параметры. [Программа радиометра](../../../tutorials/scenarios/S02/main.py)

## Изменить мир из конструктора в Python

В `world.py` функция `make_world()` создаёт мир через `World.draft`. Здесь задайте модели, размещение приборов и цели. В `world.calibration` укажите значения в `values` и границы в `limits`. Используйте совместимые единицы Astropy. Например, замените `1000.0 * u.Jy` на `1.8 * u.kJy` для `sefd`. Если Astropy не распознаёт единицу границ, APS сохраняет исходный словарь. Проверьте единицу перед расчётом.

В `world.goal_series` укажите общую экспозицию, например `exposure=4 * u.s`. Чтобы изменить только одну цель, добавьте в её запись в `goals` поле `'exposure': 4100 * u.ms`. В `parameters` цели укажите только отличающиеся параметры. Для отдельных наблюдений в `world.observe_series` задайте экспозицию в нужной записи `requests`.

В S03 сначала разместите станцию вызовом `world.place(station='BADARY')`. Затем вызовите `world.place(instrument='feed-BADARY')`. Приёмник использует `carrier_id` из своей записи в `system_instruments`. Если станция на доске имеет другое имя, укажите его в `on`. Станция должна соответствовать носителю в модели.

Три приёмника S03 используют общие условия наблюдения. Чтобы отключить один приёмник, замените в его записи `'observation_contract': observation_contract` на `'observation_contract': {**observation_contract, 'available': False}`. Другие приёмники сохранят настройки. Для исходного скана нужны все три станции.

В S05 укажите имя КА и подпись на доске.

<!-- example: fragment component -->
```python
world.component(
    spacecraft='body',
    title='КА-1',
)
```

У `spacecraft`, `antenna` и `ground_antenna` роль носителя. У `sky_source` роль цели, у `receiver` роль прибора, у `radio` роль передатчика. Для других ролей задайте `id`, `kind`, `roles` и `title`. Например, у станции `ground-a` сохраните `roles=['carrier', 'receiver']`.

Для каждой роли модели задержек укажите файл проекта. Например, `world.input_file('eop')` возвращает таблицу ориентации Земли. В разделе **Входные файлы** загрузите другую таблицу. Укажите полный относительный путь в `world.input_file('evening/C04.cat')`. Сохраните `world.py` и выполните **APS: Применить вычисления**. Дополнительные поля и ссылки на файлы задаются в `make_world()` аргументом `inputs` при вызове `World.draft`. Сами таблицы сохраните в хранилище проекта.

В [проекте S08](../../../tutorials/scenarios/S08/main.py) программа получает один мир из [world.py](../../../tutorials/scenarios/S08/world.py). Положение и нормаль секции задаются в геометрии телескопа. Для сравнения двух расчётов используйте функцию `compare` в [variants.py](../../../tutorials/scenarios/S08/variants.py). На вход подайте результаты `plan`, `execution`, `measurements`, `estimate` в виде словарей. Для опорного расчёта добавьте к этим именам префикс `reference_`. Функция сверяет два исполнения с их планами и возвращает отчёт. При [запуске из приложения](../../app/guide/code.md#где-изменить-физику-опыта) скрипт читает результаты через `read_result` и пишет отчёт в формате JSON.

Если несколько компонентов используют одну модель, задайте её имя один раз в `world.bind`. Слева укажите компонент на доске, справа — объект модели.

<!-- example: fragment bind -->
```python
world.bind(
    input_ref="transmitting-spacecraft",
    objects={
        "body": "spacecraft",
        "receiver": "instrument:receiver",
        "radio": "transmitter:radio",
    },
)
```

В каталоге принятого проекта с установленными моделями выполните `python main.py`. При запуске `@experiment` вызывает соседнюю `make_world()` и передаёт объекты MSB в `run_experiment(planner, project)`. При импорте вычисления не запускаются. [Настройка путей и анализ результатов](../TUTORIALS.md). Для расчёта на сервере примените те же файлы в [IDE](../../app/guide/code.md) и выполните **APS: Запустить принятые вычисления**.

## Обновить файл проекта из Python

Для клиента `RemotePlanner` укажите имя в проекте. Сохраните ответ первой загрузки. Он нужен для проверки при замене.

<!-- example: remote replace_file -->
```python
name = "geometry/mesh.vtk"
original = remote.upload_file("first.vtk", filename=name)
updated = remote.upload_file("second.vtk", filename=name, replace=original)
```

Если другой автор уже заменил исходный файл, сервер отклонит несовместимую правку. Ранее принятые программы сохранят исходный вход. При новом применении выберите файл повторно. В скрипте проекта используйте [input_path и output_path](../../app/guide/code.md#использовать-файл-проекта-в-скрипте).

## Продолжить расчёт в блокноте

Следующие вызовы используют `planner`, `intent` и `plan` из вашего опыта.

| Задача | Вызов | Что проверить |
| --- | --- | --- |
| Повторно проверить план | `checked = planner.check(plan)` | Статус и нарушения новой версии |
| Изменить начало скана | `draft = planner.edit(plan, changes=[{'action_id': plan.actions[0].name, 'patch': {'start_s': 65.}}])` | `draft` требует новой `check` |
| Исправить выбранное окно | `planner.repair(draft, window_s=[60., 100.])` | Найден ли допустимый вариант |
| Выполнить L2/L3 и включённый L4 | `result = planner.evaluate(intent)` | `feasible`, `twin.success`, `science` |
| Получить измерения | `data = planner.synthesize(execution)` | Выбран ли генератор и доступны ли его физические входы |
| Оценить измерения | `science = planner.infer(data)` | Единицы, ковариация, область применимости |
| Вызвать предметное действие | `planner.run_task(result, task='evaluation_measurements')` | Контракт задачи в каталоге |

Клонируйте вход, измените параметры и вызовите `planner.configure(project, entity=changed.to_dict())`. Сохраните новый результат отдельно от опубликованного.

`planner.get_catalogue()['public_operations']` содержит параметры, типы входов
и выходов доступных операций. `planner.validate_request('schedule', intent, {})`
проверяет запрос без запуска модели.
Проверка схемы не подтверждает физическую допустимость.

## Связать операции и подключить другую модель

В `planner.pipeline` MSB передаёт результат шага следующему шагу. Задайте операции, зависимости, входы и бюджет. Для сохранения и очереди используйте `PipelineDefinition` и `run_pipeline`. [Повторные научные расчёты](../../../tutorials/workflows/10_science_workflow.py)

В `planner.workflow` функция `validate_pipeline(planner, definition, bindings=inputs)` проверяет схему. Функция `pipeline_operation(planner.operation_catalogue, definition.steps)` выбирает очередь по операциям. Для проверки прав получите контракт заявки и шагов через `request_operations`.

Модуль `planner.catalogue` предоставляет `configurable_types()` для создания входов и
`catalogue_manifest(planner)` для получения типов, операций, портов и схем полей.
`installed_operations(plugins=...)` возвращает реестр задач и каталог операций выбранных модулей.

`planner.storage.model_inputs.model_files(document)` перечисляет наборы файлов физической модели.
Передайте `store`, чтобы закрепить эти файлы в проекте. Сохранённые ссылки пригодны для повторного расчёта.
При копировании проекта перенесите файлы и вызовите `restore_model_files(store, project_id, files)`.

`planner.program_source.resolve_parameter_target(entity, path)` возвращает путь и значение поля в снимке.
Для строки списка укажите её неотрицательный индекс или уникальную пару из двух непустых строк, например `{"parameter_id": "sefd"}`.

`spacecraft_parameter_fields(product)` из `planner.authoring` перечисляет редактируемые поля модели аппарата.
Каждая запись содержит путь, единицу модели, источник и значение. Для неизвестной величины возвращается `None`.

Для правки расписания передайте в `planner.authoring.revise_observations` расписание, исходную программу, новое имя и список правок. Новая программа сохранит допустимое окно. Функция `position_series(twin, snapshot)` из `planner.physics.telemetry` читает эпоху, систему и единицы трёх координат из результата.

Полные самостоятельные примеры:
[внешний L1](../../../tutorials/optimization/07_external_optimizer.py),
[L2](../../../tutorials/optimization/08_external_scheduler.py),
[L3 MuJoCo](../../../tutorials/mechanics/01_mujoco_example.py),
[L4](../../../tutorials/antenna/16_external_spectrum.py),
[L5 PPO](../../../tutorials/antenna/15_external_ppo.py).
[Подключение модулей](EXTENSIONS.md), [Хранение проекта](STORAGE.md).
