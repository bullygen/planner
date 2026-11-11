# Наблюдения, обслуживание и переходы аппарата

L2 превращает желаемую программу в расписание. Для космического телескопа
недостаточно разместить непересекающиеся экспозиции: к каждому началу
аппарат должен прийти с допустимыми ориентацией, скоростью, моментами
маховиков и запасами ресурсов. Состояние зависит от предыдущих команд.
Поэтому GDS получает длительности и подтверждения переходов от настоящей
SOAP через Python-библиотеку SoapAdapter.

Общий способ вызова — `MissionPlanner.schedule(intent)`, затем проверка
результата и `simulate(schedule)`. Выбор алгоритма находится в
`scenario.profile`. Синтез измерений подключается отдельно; расписание
без научной части остаётся полноценной задачей времени и ресурсов.
Общий интерфейс L2 описан в [руководстве GDS](../optimization/gds.md),
исполнение — в [главе L3 аппарата](../../L3_simulator/spacecraft/simulator.md).

## Одиночное наблюдение: `observation_goal`

```python
observation_goal(source, *, duration_s, windows, contract, orientation,
                 time_quantum_s=60, optional=False, survey_id=None, sandbox=False)
```

Функция возвращает `ObservationGoal` и проверяет описание наблюдения.
Она не запускает динамику. `source` содержит `source_id`, координаты
`ra_rad`/`dec_rad` в ICRF, `mode`, независимые значения `priority`,
`scientific_value`, `urgency`. Координаты заданы в радианах.

`windows` — список `TimeWindow` с секундами относительно эпохи сценария.
Длительность должна быть положительной, кратной сетке и помещаться
хотя бы в одно окно. Для `point` по умолчанию допускаются 20–60 минут.
Явный `sandbox=True` дополнительно разрешает короткие интеграционные
экспозиции от двух секунд. Он не разрешает пропустить SOAP или ограничения
наведения; кратность сетке и прочие проверки сохраняются.
Это граница данного конструктора, не универсальное физическое ограничение
экспозиции телескопа.

| Поле `contract` | Назначение |
| --- | --- |
| `roll_rad` | Крен вокруг направления наблюдения, рад |
| `pointing_tolerance_rad` | Допустимая ошибка ориентации, рад |
| `partial_science_allowed` | Явное разрешение частичного научного результата |
| `instrument` | Имя прибора, происхождение параметров, исключительные ресурсы, мощность, полосы и потоки записи |
| `predicates` | Имена условий по группам, если они заданы |
| `memory` | Необязательные `storage_policy` и оценка `estimated_bytes` |
| `flag_is_calibration_needed`, `calibration_request` | Явная потребность и запрос калибровки Single Dish |

В `orientation` задаются `telescope_axis_body` и `reference_axis_body`.
По координатам источника и крену строится целевой кватернион. Физическое
преобразование объяснено в [руководстве ориентации](../../physics/spacecraft/orientation.md).
Все наблюдения занимают ресурс `spacecraft` и ресурсы прибора.
Оценка памяти в описании цели не заменяет действительную запись в L3.

Для `scan_spacecraft` контракт дополнительно задаёт `velocity_rad_s`,
`attitude_trajectory` и пределы `max_angular_rate_rad_s`. Для `scan_bkna`
нужен `instrument_contract` с описанием сканирования поля. Конструктор
не выдумывает траекторию по названию режима. `spectral_survey` требует
принадлежности к обзору, заданной `survey_id`.

<!-- example: runnable point_observation_contract -->
```python
from mission_planner.domain import TimeWindow
from mission_planner.scenarios.spacecraft.spacecraft_mission import observation_goal

source = {'source_id': 'example-source', 'frame': 'ICRF', 'ra_rad': 1.0,
          'dec_rad': 0.3, 'mode': 'point', 'priority': 2,
          'scientific_value': 1, 'urgency': 0}
contract = {
    'roll_rad': 0, 'pointing_tolerance_rad': 1e-4,
    'partial_science_allowed': False,
    'instrument': {'name': 'example-receiver', 'provenance': {'synthetic': True},
                   'exclusive_resources': ['receiver'], 'additional_power_w': 20,
                   'bands': [], 'recording_streams': []},
}
goal = observation_goal(source, duration_s=1200,
    windows=[TimeWindow(name='opportunity', start_s=0, end_s=2400)],
    contract=contract, orientation={'telescope_axis_body': [1, 0, 0],
                                   'reference_axis_body': [0, 0, 1]})
assert goal.kind == 'point' and goal.duration_s == 1200
assert goal.resources == ['spacecraft', 'receiver']
assert goal.parameters['soap'] == {'kind': 'stop'}
assert 'target_quaternion_wxyz' not in contract
print(goal.name, goal.parameters['target_quaternion_wxyz'])
```

Мощность и прибор здесь явно учебные, запись не задана. Пример показывает
контракт удержания направления, а не научную чувствительность.

### `goals_from_catalogue` и цельный спектральный обзор

`goals_from_catalogue(catalogue, horizon_s, contracts=..., orientation=...,
time_quantum_s=60, seed=42, optional=True, source_ids=None)` возвращает `Goals`.
Можно передать список источников или соответствующий `DataProduct`, выбрать
непустое подмножество по уникальным `source_ids`. Отключённые источники
пропускаются; у каждого выбранного источника нужен контракт.

Экспозиция берётся из `contract['required_exposure_s']`, затем из поля
источника с тем же именем. Если её нет, выбирается целое число шагов сетки
из `duration_range_s` воспроизводимым генератором с указанным `seed`.
Это способ задания учебной программы, а не вычисление необходимой
экспозиции из потока источника.

Для обзора используется отдельный
`spectral_survey_intent(scenario, sources, name=..., start_s=..., end_s=...,
contracts=..., orientation=...)`. Он требует не менее двадцати различных
точек из каталога сценария и общего окна 4–8 часов. Экспозиция каждой точки
задаётся явно; сумма экспозиций не должна превышать окно ещё до учёта
поворотов. Эпоха и начальное состояние остаются исходными.

`spectral_survey_block(schedule, survey_id, start_s=..., end_s=...)`
сохраняет динамически проверенный обзор как `PlanNode` режима `EXPANDABLE`.
Нужны все точки, их переходы и калибровки, без посторонних действий внутри.
Фактически занятый интервал также должен иметь длительность 4–8 часов.
Перемещение блока требует новой проверки; прежнее исполнение не переносится
автоматически на другое время.

## Построение пачки КРСДБ: `scan_batch`

```python
scan_batch(science_source_id, calibrator_id, *, scan_count, scan_duration_s,
           service_s, calibration_duration_s, window_start_s, window_end_s,
           bands, routine_parameters, calibration_parameters,
           service_parameters, batch_id='svlbi-batch')
```

Возвращаются `(Goals, constraints)`. Ограничения нужно добавить в
`scenario.config['constraints']`. Они сохраняют последовательность и
неразрывность каждой пары «обслуживание → скан».

`scan_count` — положительное целое; научная экспозиция — 10–300 с;
`service_s` — не менее 1 с; экспозиция калибратора положительна.
Все интервалы заданы в секундах. `routine_parameters` и
`calibration_parameters` задают **раздельные** наведения и режимы записи.
Конструктор копирует параметры, поэтому их последующее изменение снаружи
не меняет созданные цели.

`service_parameters` содержит ровно `additional_power_w`, конечную
неотрицательную мощность. Обслуживание наследует направление и допуск
следующего скана, выполняет `stop`, не записывает научные данные.
Между его концом и началом скана нет свободной паузы:

$$
t_{\mathrm{scan}}^{\mathrm{start}}=t_{\mathrm{service}}^{\mathrm{end}}.
$$

Перенаведение и ожидание допустимы перед обслуживанием. Калибровка
ставится после каждой полной тройки и до следующего научного скана.
Общая экспозиция, пауза и количество изменяются согласованно через
[переменные L1](../../L1_optimizer/spacecraft/interferometry.md).

<!-- example: runnable build_svlbi_scan_batch -->
```python
from collections import Counter
from mission_planner.scenarios.svlbi import demo_intent, scan_batch

base = demo_intent(scan_count=1)
science = next(g for g in base.goals.get_items() if g.kind == 'science_scan')
goals, constraints = scan_batch(science.target_id, 'synthetic-calibrator',
    scan_count=3, scan_duration_s=10, service_s=1, calibration_duration_s=10,
    window_start_s=0, window_end_s=100, bands=['GP3'],
    routine_parameters=science.parameters, calibration_parameters=science.parameters,
    service_parameters={'additional_power_w': 20}, batch_id='three-scans')
assert Counter(g.kind for g in goals.get_items()) == {
    'science_scan': 3, 'calibration_scan': 1, 'service_scan': 4}
assert len(constraints) == 7
assert sum(rule['expression'].get('max_gap_s') == 0 for rule in constraints) == 4
print([g.name for g in goals.get_items()])
```

В примере калибратор совпадает по учебному наведению с научной целью.
При реальных разных источниках нужен собственный кватернион калибратора;
конструктор не вычисляет его из одного текстового идентификатора.

## Каталог и выбор калибратора

`catalogue(scenario)` читает сохранённый `DataProduct` из
`config['svlbi_calibration']['catalogue']`. Сетевые запросы во время поиска
не выполняются. `resolved_sources(scenario)` объединяет координаты этого
каталога и каталога сценария; одно имя с разными координатами даёт
`CALIBRATION_SOURCE_CONFLICT`.

`calibration_request(goal, scenario)` проверяет явные требования:
роль `flux`/`phase`/`bandpass`/`instrumental`, полосы, максимальное угловое
расстояние, минимальные потоки по полосам в Jy, компактность, допустимую
относительную переменность, возраст измерений в сутках и
`required_station_ids`. У этих станций должны быть объявлены полосы
и положительные SEFD. Неизвестные пороги не заменяются удобными значениями.

Угловое расстояние используется как фильтр каталога:

$$
\theta=\arccos\!\left(\operatorname{clip}
  (\boldsymbol{s}_{\mathrm{science}}\cdot\boldsymbol{s}_{\mathrm{cal}},-1,1)\right).
$$

Здесь направления единичные; для сравнения с `max_separation_deg` результат
переводится в градусы. Этот угол не является длительностью поворота.

### `calibration_options(scenario, goals, original)`

Возвращает `(options, rejected)` для одной цели `calibration_scan`.
Она должна ссылаться на свою тройку одного источника и обслуживание.
Каждый вариант содержит `source`, копии `goal` и `service`, запись качества
`quality`. Список отклонений содержит имя источника и причины исключения.

Полный контракт калибратора в `svlbi_calibration['contracts'][source_id]`
задаёт `duration_s`, `windows_s`, `roll_rad`, `pointing_tolerance_rad`,
`additional_power_w`, `bands`, `recording_streams`, `provenance`.
Его окна пересекаются с окнами исходной цели, горизонтом и сроком годности
всех использованных измерений. Только интервалы достаточной длины
сохраняются как варианты размещения.

Если характеристики калибратора имеют несколько независимых времён
измерения, общая допустимая область по возрасту равна:

$$
t_{\mathrm{valid}}^{\mathrm{start}}=\max_j t_j,\qquad
t_{\mathrm{valid}}^{\mathrm{end}}=\min_j t_j+86400\,A.
$$

Возраст `A` задан в сутках по 86400 SI-секунд. Учитываются также опорные
даты исходных измерений модели потока. Свежая оценка потока не омолаживает
старую оценку компактности или переменности. При пустом пересечении
источник отбрасывается.

<!-- example: runnable svlbi_calibrator_options -->
```python
from mission_planner.scenarios.svlbi import catalogue_demo_intent
from mission_planner.scenarios.svlbi_calibration import calibration_options

intent = catalogue_demo_intent()
goal = next(g for g in intent.goals.get_items() if g.kind == 'calibration_scan')
before = intent.to_dict()
options, rejected = calibration_options(intent.scenario, intent.goals, goal)
assert {row['source']['source_id'] for row in options} == {
    'synthetic-near', 'synthetic-far'}
assert any(row['source_id'] == 'synthetic-variable' for row in rejected)
assert intent.to_dict() == before
for row in options:
    assert row['service'].target_id == row['goal'].target_id
    print(row['source']['source_id'], row['quality']['separation_deg'])
print('Исключения:', rejected)
```

Это синтетический каталог с явно заданными измерениями. Полученные варианты
ещё не имеют подтверждённых поворотов или видимости на всём интервале.

`receiver_contract(contract, mode=None)` возвращает общий контракт либо
его явно заданный именованный режим. Если нужного режима нет, возвращается
`None`; физические поля научного источника не копируются вместо него.
Формат режимов описан в [главе L1](../../L1_optimizer/spacecraft/interferometry.md).

### Физический выбор и повторная проверка

L2 перебирает сочетания подходящих калибраторов через
`plan_calibrations(scheduler, intent, window=None, ...)`.
В конфигурации обязательно `selection_order=['slew_s']` и конечное
`max_combinations` от 1 до 10000. Это предел сочетаний, а не число вызовов
SOAP: одно сочетание может потребовать много физических проб.

Для каждого варианта строится расписание с полным предшествующим
исполнением. Среди полученных `FEASIBLE` выбирается наименьшая суммарная
длительность действий SOAP `slew`. Этот алгоритм не обещает глобального
минимума по всем возможным расписаниям даже при переборе всех сочетаний.
В `diagnostics['svlbi_calibration_selection']` сохраняются попытки,
исключения, объём рассмотренной области и `global_optimum_proven=False`.

Если подходящих сочетаний нет, результат `INFEASIBLE`. Если сочетания есть,
но ни один расчёт не дал подтверждённого плана, результат `TIMEOUT` с
`SVLBI_CALIBRATION_SEARCH_UNCONFIRMED`. Он не доказывает физическую
невозможность сеанса. Зафиксированные пары калибровки и обслуживания
автоматически не переназначаются.

`calibration_violations(schedule)` возвращает список `Violation`:
повторно сверяет параметры выбранного контракта, окна и общую доступность
всех требуемых станций для калибровки и трёх научных сканов.
Флаг `geometry_only=True` используется геометрическим L4; он не подтверждает
поток, отношение сигнала к шуму или перенос усилений.

## Последовательность и подтверждённое исполнение

`sequence_actions(schedule)` выбирает действия КРСДБ, в том числе внутри
общей миссии `spacecraft`, если они имеют `fixed_session_id`.
`sequence_violations(schedule, allow_pending=False, geometry_only=False)`
проверяет взаимные ссылки, общий режим, длительности, порядок и обслуживание.
Отсутствие ошибок этого отдельного проверяющего метода не заменяет
полную проверку расписания GDS и динамики.

`execution_dependencies(schedule, executed_actions, allow_pending=False)`
возвращает `(usable_actions, violations)`. Входной список — действия,
которые исполнитель уже подтвердил. Метод только исключает зависимые
действия, не рассчитывает и не восстанавливает их исполнение:

- отсутствие обслуживания исключает соответствующий скан;
- отсутствие общей калибровки исключает её научную тройку;
- отказ отдельного научного скана не отменяет остальные измерения тройки.

`allow_pending=True` нужен внутренней проверке неполной начальной части
сеанса, где будущая калибровка ещё может отсутствовать. Для итогового L4
она должна реально исполниться. Этот флаг не разрешает научному результату
использовать неподтверждённую калибровку.

<!-- example: runnable svlbi_dependency_projection -->
```python
from mission_planner.domain import Action, ScheduleCandidate
from mission_planner.scenarios.svlbi import demo_intent
from mission_planner.scenarios.svlbi_sequence import execution_dependencies

intent = demo_intent(scan_count=3)
actions = [Action(name=g.name, goal_id=g.name, target_id=g.target_id, kind=g.kind,
                  start_s=g.windows[0].start_s, duration_s=g.duration_s,
                  resources=g.resources, parameters=g.parameters)
           for g in intent.goals.get_items()]
plan = ScheduleCandidate(name='dependency-example', scenario=intent.scenario,
                         goals=intent.goals, actions=actions)
calibration = next(a for a in actions if a.kind == 'calibration_scan')
# Искусственно заданная маска для проверки связей, не выход SOAP.
mask = [a for a in actions if a.goal_id != calibration.goal_id]
usable, violations = execution_dependencies(plan, mask)
assert not any(a.kind == 'science_scan' for a in usable)
assert sum(v.code == 'SVLBI_CALIBRATION_NOT_EXECUTED' for v in violations) == 3
print([v.code for v in violations])
```

Пример показывает действие маски на связи. Это не моделирование физического
отказа калибратора и не подтверждение наведения сканов.

## Как GDS получает длительность перенаведения

`SpacecraftCallbacks` соединяет публичный API GDS и исполнитель аппарата.
В сценарии нужны `transition['duration_grid_s']`,
`transition['angular_rate_tolerance_rad_s']` и
`transition['max_native_evaluations']`. Сроки конечны, положительны,
кратны базовой `time_quantum_s`; повторные значения удаляются и сортируются.

Для новой операции проверяется состояние после всех предыдущих команд.
Если фактическая ориентация уже находится в допуске и угловая скорость
достаточно мала, дополнительный переход может иметь нулевую длительность:

$$
\left\|\operatorname{rotvec}(R_{\mathrm{target}}^{-1}R_{\mathrm{actual}})\right\|
\leq\varepsilon_q,
\qquad
\|\boldsymbol\omega\|\leq\varepsilon_\omega.
$$

Матрицы вращения получены из кватернионов, угол — в радианах,
скорость — в рад/с. При ненулевом начале состояние подтверждается расчётом
предшествующей программы; оно не заменяется исходным кватернионом.

В остальных случаях последовательно испытываются сроки заданной сетки.
Для каждого запускается реальная программа с предложенным поворотом.
Первый подтверждённый срок — минимум **среди проверенных узлов сетки**,
а не доказанный непрерывный минимум динамической задачи. Таймаут или ошибка
вычисления не превращаются в доказательство недопустимости всех сроков.

На более крупной сетке планирования физический переход резервирует
достаточное целое число слотов:

$$
n_{\mathrm{slots}}=\left\lceil\frac{T_{\mathrm{slew}}}{q_{\mathrm{plan}}}\right\rceil.
$$

Остаток слота учитывается как ожидание или удержание; измеренная физическая
длительность не заменяется произвольным коэффициентом от угла.

`transition_action(goal, start_s, duration_s, configuration)` создаёт
действие поворота к заданной цели, а `goal_for_transition(action)` —
согласованную служебную цель. Они оформляют уже выбранный срок, не измеряют
его. `install_callbacks(problem, scenario, goals, twin=..., ...)` подключает
эти функции к задаче GDS; в обычной работе это делает `GdsScheduler`.

## Сеанс по окнам: `allocate_session` и `SvlbiWindowScheduler`

`allocate_session(intent, windows)` возвращает `MissionAllocation`.
Каждое окно содержит `window_id`, `start_s`, `end_s`, `quantum_s`, `goal_ids`.
Назначение задаёт пользователь или L1; функция не угадывает, в каком окне
научно выгоднее наблюдать источник.

Каждая свободная цель назначается ровно одному окну. Цели входных
`FROZEN`/`REFERENCE` блоков учитываются отдельно, а блок целиком должен
поместиться в одно окно. Нельзя разделять пачку, её обслуживания и
калибровки. Разгрузка и связанная стабилизация также принадлежат одному окну.

Окна не пересекаются; промежутки между ними допустимы. Последнее окно
заканчивается на полном горизонте, чтобы конечное ожидание тоже прошло L3.
Начала, концы и шаги согласуются с базовой сеткой. Нужен исходный
`svlbi` intent без `initial_schedule`; предпочтительные начала задаются
через `decisions`. Для `sandbox=False` горизонт должен быть 2–3 суток.
Короткий sandbox не является подтверждением такого многосуточного сеанса.

Результат распределения имеет `status='ALLOCATED'` и
`physical_execution_confirmed=False`. Физическое исполнение только
предстоит вычислить. `SvlbiWindowScheduler.plan(intent)` читает окна из
`scenario.config['session_windows']` и уточняет их последовательно.

<!-- example: runnable svlbi_window_execution -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.domain.plans import require_checked
from mission_planner.plugins.outer.svlbi import allocate_session
from mission_planner.scenarios.svlbi import demo_intent

intent = demo_intent(scan_count=1)
windows = [{'window_id': 'whole', 'start_s': 0,
            'end_s': intent.scenario.horizon_s,
            'quantum_s': intent.scenario.time_quantum_s,
            'goal_ids': [g.name for g in intent.goals.get_items()]}]
allocation = allocate_session(intent, windows)
assert allocation.status == 'ALLOCATED'
assert allocation.summary['physical_execution_confirmed'] is False
intent.scenario.config['session_windows'] = windows
intent.scenario.profile.scheduler = 'svlbi_windows'
project = MissionProject(name='short-window-session')
project.add_item(intent)
planner = MissionPlanner(project)
plan = planner.schedule(intent)
require_checked(plan)
summary = plan.diagnostics['session_windows']
assert summary['status'] == 'REFINED'
assert summary['validated_until_s'] == intent.scenario.horizon_s
execution = planner.simulate(plan)
assert execution.success
assert len([a for a in execution.executed_actions if a.kind == 'science_scan']) == 1
print(summary['status'], summary['validated_until_s'])
```

Пример выполняет настоящее планирование и SOAP для одного короткого окна.
Научная генерация выключена. При разбиении большого сеанса размер локальной
задачи GDS уменьшается, но физическое состояние проверяется повторным
расчётом всей предшествующей программы от исходных эпохи и состояния.
Окна не перезапускают аппарат с первоначальными запасами батареи и памяти.

В `diagnostics['session_windows']` находятся ход уточнения `history`,
`validated_until_s`, полный горизонт, наибольший размер сетки GDS
`max_gds_grid_cells` и описание способа восстановления состояния.
При полном успехе `session_hierarchy` сохраняет дерево «сеанс → окно →
пачка или служебная группа». Внутренние действия имеют локальные времена,
а смещения узлов восстанавливают абсолютное время сценария.

`session_hierarchy(schedule, windows)` требует проверенный план и полного
покрытия действий окнами. Это представление существующего результата,
не новый запуск планирования. `SvlbiWindowScheduler.repair(schedule,
feedback, window_s=..., goal_ids=..., quantum_s=...)` требует явного окна
исправления; без него возникает `SVLBI_REPAIR_WINDOW_REQUIRED`.
Защищённые действия и прошлое сохраняются правилами общего L2.

## Разгрузка маховиков и восстановление

`dump_and_stabilize(...)` создаёт две связанные цели и ограничение соседства.
Длительности, мощности, пределы остаточных моментов маховиков, допуск
угловой скорости и целевое наведение задаются явно. Вся последовательность
«разгрузка → стабилизация → наблюдение» затем проверяется L3.

`stabilization_after_dump(delta_v_mm_s, policy='nominal')` реализует
заданное проектом правило времени, а не выведенный закон механики:

$$
T_{\mathrm{nominal}}=70\,\mathrm{s}
 +14\,\frac{\mathrm{s}}{\mathrm{mm}/\mathrm{s}}\,\Delta v,
\qquad T_{\mathrm{pessimistic}}=3600\,\mathrm{s}.
$$

В аргумент передаётся численное приращение скорости в мм/с.
Оно должно быть конечным и неотрицательным. В полном расчёте приращение
измеряет SOAP; выбор `delta_v_measure='total'` означает сумму модулей
приращений, `'net'` — модуль итогового вектора. При противоположных импульсах
это разные величины. Указанное время не отменяет проверки остаточных
моментов и угловой скорости.

<!-- example: runnable spacecraft_stabilization_rule -->
```python
from mission_planner.scenarios.spacecraft.spacecraft_propulsion import stabilization_after_dump

assert stabilization_after_dump(0) == 70
assert stabilization_after_dump(2) == 98
assert stabilization_after_dump(2, policy='pessimistic') == 3600
print('Проектное время для 2 мм/с:', stabilization_after_dump(2), 'с')
```

## Чтение статуса наблюдений: `observations_report`

```python
observations_report(entity, *, offset=0, limit=100)
```

Для общей программы `spacecraft` функция принимает `ExperimentIntent`,
`ScheduleCandidate`, `TwinRunResult` или `PlanEvaluation` и возвращает
словарь страницы наблюдений. `offset` — неотрицательное целое, `limit` —
целое от 1 до 100. КРСДБ имеет отдельное представление результатов.

В записи есть координаты, режим и прибор, ресурсы, длительность и окна,
плановые времена, научная ценность и условия. Неизвестные частота, полоса,
оценка памяти или доля выполнения остаются `None`. Большая траектория
ориентации не копируется в каждую строку; указывается поле и число отсчётов.

<!-- example: runnable spacecraft_observation_status -->
```python
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.spacecraft.spacecraft_observations import observations_report

intent = demo_intent(exposure_s=3, scan_count=1)
report = observations_report(intent, limit=1)
row = report['observations'][0]
assert report['total'] == 1
assert row['obs_type']['status'] == 'PENDING'
assert row['checks']['stage'] == 'intent'
assert row['checks']['l3_validated'] is False
assert row['interval']['moment_start'] is None
assert row['value']['completion_fraction'] is None
print(row['obs_type'], row['checks'])
```

В проекте та же операция доступна через
`planner.run_task(entity, task='spacecraft_observations', offset=0, limit=100)`.
Она читает сохранённое состояние и не запускает модели.

| Статус | Основание |
| --- | --- |
| `PENDING` | Только постановка, черновик или ещё неподтверждённое расписание |
| `LOCKED` | Действие защищено от редактирования; физическая допустимость этим не доказана |
| `FEASIBLE` | Цель присутствует в актуальном проверенном расписании |
| `FEASIBLE_WITH_REPAIR` | Есть также подтверждение исправления именно этой версии |
| `COMPLETED` | Подтверждённая полная длительность L3 либо относящийся к этому плану научный статус |
| `FAILED`, `SKIPPED`, `BLOCKED` | Невыполненная часть, пропущенная необязательная цель либо отсутствие необходимого подтверждения |

Нужно читать и `checks`: стадия `intent`/`schedule`/`execution`/`science`,
признаки L2/L3 и блокировки. Само слово `COMPLETED` на стадии исполнения
ещё не утверждает научную чувствительность. Научные статусы берутся только
из оценки, относящейся к той же версии плана. Несовпадение плана и маски
исполнения даёт `OBSERVATION_CONTEXT_MISMATCH`.

## Где посмотреть определения

| API | Исходный модуль |
| --- | --- |
| `observation_goal`, обзор и его блок | [spacecraft_mission.py](../../../src/mission_planner/scenarios/spacecraft/spacecraft_mission.py) |
| `goals_from_catalogue` | [spacecraft.py](../../../src/mission_planner/scenarios/spacecraft/spacecraft.py) |
| `scan_batch`, учебные входы | [svlbi.py](../../../src/mission_planner/scenarios/svlbi.py) |
| Каталог, запрос и варианты калибратора | [svlbi_calibration.py](../../../src/mission_planner/scenarios/svlbi_calibration.py) |
| Последовательность и маска исполнения | [svlbi_sequence.py](../../../src/mission_planner/scenarios/svlbi_sequence.py) |
| Физические пробы переходов | [spacecraft_callbacks.py](../../../src/mission_planner/plugins/scheduler/spacecraft/spacecraft_callbacks.py) |
| Распределение и уточнение окон | [allocate_session](../../../src/mission_planner/plugins/outer/svlbi.py), [SvlbiWindowScheduler](../../../src/mission_planner/plugins/scheduler/svlbi_windows.py) |
| Разгрузка и стабилизация | [spacecraft_propulsion.py](../../../src/mission_planner/scenarios/spacecraft/spacecraft_propulsion.py) |
| Представление наблюдений | [spacecraft_observations.py](../../../src/mission_planner/scenarios/spacecraft/spacecraft_observations.py) |

[Примеры Python](../../TUTORIALS.md) · [Руководство](../../README.md).
