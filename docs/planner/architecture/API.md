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

Полные самостоятельные примеры:
[внешний L1](../../../tutorials/optimization/07_external_optimizer.py),
[L2](../../../tutorials/optimization/08_external_scheduler.py),
[L3 MuJoCo](../../../tutorials/mechanics/01_mujoco_example.py),
[L4](../../../tutorials/antenna/16_external_spectrum.py),
[L5 PPO](../../../tutorials/antenna/15_external_ppo.py).
[Подключение модулей](EXTENSIONS.md), [Хранение проекта](STORAGE.md).
