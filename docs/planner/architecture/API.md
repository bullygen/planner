# Собрать опыт в Python

Создайте вход модели. Задайте источники, приборы, экспозиции и ограничения. Сохраните вход в проекте. Операции `MissionPlanner` возвращают расписание, исполнение, измерения и научную оценку.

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

В графе вызовите `planner.prepare(program)`, затем передайте результат в `schedule`. Подготовка связывает мир с физическими моделями. По готовому исполнению `synthesize` строит измерения, а `infer` оценивает параметры. [Программа радиометра](../../../tutorials/scenarios/13_single_dish_program.py)

## Изменить мир из конструктора в Python

Откройте `world.py` проекта. Функция `make_world()` начинает описание вызовом `World.draft`. В этом файле задаются модели, расположение приборов, цели, экспозиции и калибровки. При правке сохраняйте единицу исходного поля или передайте совместимую величину Astropy. Например, для чувствительности `sefd` можно заменить `1000.0 * u.Jy` на `1.8 * u.kJy`.

В модели задержек каждая роль выбирает файл проекта. Например, `world.input_file('eop')` возвращает выбранную таблицу ориентации Земли. Откройте **Входные файлы** проекта, загрузите другую таблицу и укажите её имя в той же строке, например `world.input_file('evening/C04.cat')`. Если имена файлов совпадают, укажите полный относительный путь проекта. Сохраните `world.py` в IDE и примените граф. Для отдельного запуска Python оставьте рядом `world_inputs.json`. Для расчёта задержек нужны также байты выбранных файлов в хранилище проекта.

В S08 `world.use` подключает общий файл `telescope.py`. Каждый мир передаёт координаты, нормаль секции и экспозицию.

В [уроке S08](../../../tutorials/scenarios/17_sunshade_geometry.py) аргумент `analysis='compare'` в `project_program` указывает функцию анализа. Поместите импорты внутрь функции. Каждый именованный параметр принимает один результат в виде словаря. Верните отчёт в формате JSON. При создании проекта из урока APS переносит функцию в `compare.py` и добавляет чтение результатов и запись отчёта. [Запуск из приложения](../../app/guide/code.md#где-изменить-физику-опыта)

Если несколько компонентов используют одну модель, задайте её имя один раз в `world.bind`. Слева укажите компонент на доске, справа — объект модели.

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

В `main.py` функция `make_project()` читает миры, а `MissionPlanner` выполняет записанную последовательность операций. В каталоге принятого проекта выполните `python main.py` с установленными моделями опыта. Для расчёта на сервере выполните в IDE **APS: Применить вычисления**, затем **APS: Запустить принятые вычисления**. Обе команды используют файлы того же проекта. [Правка в IDE](../../app/guide/code.md)

## Обновить файл проекта из Python

Для клиента `RemotePlanner` укажите имя в проекте. Сохраните ответ первой загрузки. Он нужен для проверки при замене.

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

Для физического варианта клонируйте вход, измените параметры и сохраните через
`planner.configure(project, entity=changed.to_dict())`. Опубликованные результаты
не изменяйте на месте: новая постановка должна иметь собственный результат.

`planner.get_catalogue()['public_operations']` содержит параметры, типы входов
и выходов доступных операций. `planner.validate_request('schedule', intent, {})`
проверяет запрос без запуска модели.
Проверка схемы не подтверждает физическую допустимость.

## Связать операции и подключить другую модель

`planner.pipeline` исполняет граф MSB: результат одного шага становится
входом другого. Для сохранения и очереди используйте `PipelineDefinition`
и `run_pipeline`; пример — [повторные научные расчёты](../../../tutorials/scenarios/12_science_workflow.py).
Пользователь выбирает шаги, зависимости, входы и бюджет каждого опыта.

Импортируйте `validate_pipeline`, `pipeline_operation` и `request_operations` из `planner.workflow`.
Вызов `validate_pipeline(planner, definition, bindings=inputs)` проверяет сохранённый граф.
Функция `pipeline_operation(planner.operation_catalogue, definition.steps)` выбирает очередь
по объявленным операциям. `request_operations` возвращает контракт заявки и её шагов для проверки разрешений.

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

Для правки календаря импортируйте `revise_observations` из `planner.authoring`.
Передайте расписание, исходную программу, новое имя и список правок. Функция вернёт новую
программу и сохранит допустимое окно. Функция `position_series(twin, scenario)` из
`planner.physics.telemetry` читает эпоху, систему и единицы трёх координат из опубликованного результата.

Полные самостоятельные примеры:
[внешний L1](../../../tutorials/optimization/07_external_optimizer.py),
[L2](../../../tutorials/optimization/08_external_scheduler.py),
[L3 MuJoCo](../../../tutorials/mechanics/01_mujoco_example.py),
[L4](../../../tutorials/antenna/16_external_spectrum.py),
[L5 PPO](../../../tutorials/antenna/15_external_ppo.py).
[Подключение модулей](EXTENSIONS.md), [Хранение проекта](STORAGE.md).
