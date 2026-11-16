# Собрать и выполнить свой опыт из Python

Пользователь задаёт физические входы, цели и связи между ними. В библиотеке
нет каталога готовых экспериментов. `MissionPlanner` выполняет общие операции
MSB над этими входами; предметные модели выбираются в `EngineProfile`.

## Полный короткий пример: три антенны, один скан

Координаты ниже — учебная сеть. Геодезические углы заданы в градусах,
координаты ECEF — в метрах, скорости осей — в градусах в секунду.
Источник выбран над сетью на заданную эпоху. Нулевые ПВЗ — явное упрощение
этого опыта; для научного определения ПВЗ нужны каталог и модель ошибок.

<!-- example: runnable explicit_network_api -->
```python
import math
import erfa
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import (
    EngineProfile, ExperimentIntent, Goals, MissionProject,
    ObservationGoal, ScenarioSnapshot, TimeWindow,
)
from mission_planner.physics.astrometry.geometry import times

epoch = '2026-10-09T00:00:00Z'
instant = times(epoch, 0., 0.)
ra = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
stations = [{
    'station_id': f'station-{i}', 'available': True,
    'ecef_m': erfa.gd2gc(1, math.radians(lon), math.radians(45.), 100.).tolist(),
    'initial_state': {'az_deg': 180., 'el_deg': 45.},
    'az_limits_deg': [-180., 540.], 'el_limits_deg': [5., 90.],
    'min_elevation_deg': 10., 'max_az_speed_deg_s': 10., 'max_el_speed_deg_s': 10.,
    'az_acceleration_deg_s2': 5., 'el_acceleration_deg_s2': 5., 'settle_s': 2.,
} for i, lon in enumerate((-2., 0., 2.))]
scene = ScenarioSnapshot(
    name='network', scenario='antennaarray', frame='ICRF', epoch_utc=epoch,
    horizon_s=120., time_quantum_s=5., seed=42, sandbox=True,
    profile=EngineProfile(name='physical', scheduler='gds', twin='antenna'),
    config={
        'stations': stations,
        'sources': [{'source_id': 'target', 'ra_rad': ra, 'dec_rad': math.radians(10.),
                     'frame': 'ICRF', 'enabled': True}],
        'eop': {'xp_rad': 0., 'yp_rad': 0., 'dut1_s': 0.},
        'minimum_stations_per_science_scan': 3, 'scan_duration_range_s': [20., 30.],
        'geometry_step_s': 5., 'constraints': [],
        'gds': {'iterations': 20, 'restarts': 1, 'repair_steps': 10},
    },
)
goals = Goals(name='my-observations')
goals.add(ObservationGoal(
    name='observe-target', target_id='target', kind='science_scan', duration_s=20.,
    resources=[station['station_id'] for station in stations],
    windows=[TimeWindow(name='allowed', start_s=60., end_s=100.)],
))
intent = ExperimentIntent(name='my-experiment', scenario=scene, goals=goals, seed=42)
project = MissionProject(name='my-project')
project.add_item(intent)
planner = MissionPlanner(project)
plan = planner.schedule(intent)
assert plan.status == 'FEASIBLE'
execution = planner.simulate(plan)
assert execution.success
print([(a.target_id, a.start_s, a.duration_s) for a in execution.executed_actions])
```

Окно `[60, 100]` допускает скан целиком: для длительности 20 s начало должно
лежать между 60 и 80 s. `time_quantum_s` задаёт сетку расписания; шаг физической
модели задаётся отдельно. При `INFEASIBLE` читайте `plan.violations`, при
`TIMEOUT` увеличивайте собственный бюджет поиска либо меняйте постановку.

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
и `run_pipeline`; пример — [повторные научные расчёты](../../tutorials/scenarios/12_science_workflow.py).
Пользователь выбирает шаги, зависимости, входы и бюджет каждого опыта.

Полные самостоятельные примеры:
[внешний L1](../../tutorials/optimization/07_external_optimizer.py),
[L2](../../tutorials/optimization/08_external_scheduler.py),
[L3 MuJoCo](../../tutorials/mechanics/01_mujoco_example.py),
[L4](../../tutorials/antenna/16_external_spectrum.py),
[L5 PPO](../../tutorials/antenna/15_external_ppo.py).
[Подключение модулей](EXTENSIONS.md) · [Хранение проекта](STORAGE.md).
