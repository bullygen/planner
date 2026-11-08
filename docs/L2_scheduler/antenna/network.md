# Расписание наземной антенной сети

Один сетевой скан задаёт источник, длительность и полный список участвующих
станций. Он должен одновременно поместиться в окна наблюдения, быть видимым
всеми участниками и начинаться после их перенаведения. GDS выбирает времена,
а антенные функции L2/L3 проверяют движение и непрерывное слежение.

Для обычной задачи используется `profile.scheduler='gds'` вместе с
`profile.twin='antenna'`. Для длинной программы можно явно выбрать
`antenna_windows`: тогда поиск последовательно уточняет временные окна,
сохраняя исходную эпоху и физическое предшествующее состояние.

Фабрика `demo_intent` создаёт учебную геометрию и механику без научной
генерации данных. Если критерии требуют точности ПВЗ, отдельно включается
[полная научная цепочка](../../L4_science/astrometry/eop.md).

## Что задаёт `science_scan`

| Поле цели | Содержание |
| --- | --- |
| `name` | ID цели планирования |
| `target_id` | ID источника каталога |
| `kind` | `'science_scan'` |
| `duration_s` | Требуемая длительность, с |
| `resources` | Уникальные ID участвующих станций |
| `windows` | Разрешённые интервалы, в один из которых должен войти весь скан |
| `optional` | Разрешён ли пропуск цели |
| `priority` | Приоритет планирования, не научная информация |

`minimum_stations_per_science_scan` задаёт минимальный состав основного
режима, не меньше трёх. Список станций в цели фиксирует выбранный состав;
поисковик времени не заменяет неготовую станцию произвольной другой.
Такой выбор описывается [переменными L1](../../L1_optimizer/antenna/network.md).

Критерий темпа наблюдений также требует единицы. Один сетевой скан и число
полученных задержек баз — разные счётчики: для N станций полный скан
даёт возможные пары в количестве

$$
N_{\mathrm{baselines}}=N(N-1)/2.
$$

Пригодность этих измерений дополнительно проверяет научный генератор.
Желаемый темп сам по себе не является обязательной квотой выполненных сканов.

## Как GDS получает физическое состояние

`install_callbacks(problem, scenario, goals, sources, stations, origin_s=0, ...)`
подключает функции длительности скана и перехода к публичному GDS API.
Длительность перехода сети равна времени самой медленной участвующей
станции. Более быстрая станция продолжает слежение; её скорость на границе
не обнуляется ради синхронизации.

`scheduler_state_vector(stations, sources, states=None, physical=False)`
переводит состояния в числовой формат GDS. Для каждой станции передаются
углы, скорости, время состояния, текущий источник, накопленный путь и
счётчик длинных движений. `physical` отделяет предварительное построение
областей от состояния после физического перехода.

Собирать такой вектор вручную не требуется. В частности, неизвестный
счётчик не должен заменяться физическим нулём, а индекс источника должен
соответствовать тому же каталогу. Сам числовой вектор не удостоверяет
исполнение: итоговый план проходит независимую проверку.

Подробные общие методы `compile`, `plan`, `check`, `repair`, ограничения
размера задачи и счётчики поиска описаны в [GdsScheduler](../optimization/gds.md).

## `allocate_antenna` — разбить программу на окна

```python
allocate_antenna(
    intent, *, windows=None, window_duration_s=None, max_windows=10000,
)
```

Это назначение целей окнам, ещё не физическое расписание. Вход должен
быть новой антенной задачей с `science_scan`, без исходного расписания,
размещённых фиксированных блоков и зафиксированного прошлого.
Передаётся ровно один способ разбиения:

- `window_duration_s` создаёт последовательные окна одинаковой длины
  с возможным укороченным последним;
- `windows` задаёт полный список явно.

Явное окно содержит `window_id`, `start_s`, `end_s`, `quantum_s`,
`goal_ids`. Окна должны без пробелов и перекрытий покрыть весь горизонт,
а каждая цель — быть назначена ровно один раз. Границы и локальный квант
согласуются с базовой сеткой. Пустое по целям окно допустимо.

В автоматическом варианте используются `decisions['preferred_starts_s']`.
Если предпочтительное начало отсутствует, весь допустимый диапазон цели
должен однозначно лежать в одном окне. Неоднозначное назначение даёт
`ANTENNA_WINDOW_ASSIGNMENT_REQUIRED`; произвольного выбора окна нет.

Размер местной задачи ограничивается произведением

$$
N_{\mathrm{cells}}=N_{\mathrm{goals}}\,
                   \frac{T_{\mathrm{window}}}{\Delta t_{\mathrm{window}}}.
$$

Он сравнивается с `max_gds_grid_cells`; число окон — с `max_windows`.
Разбиение уменьшает размер одной задачи GDS, но не отменяет стоимость
повторной физической проверки предшествующей последовательности.

Возвращается `MissionAllocation` со `status='ALLOCATED'`, списком окон
и назначениями. `physical_execution_confirmed` в его сводке равно `False`.

## `AntennaWindowScheduler.plan(intent)`

Настройки разбиения читаются из `scenario.config['antenna_windows']`.
Метод вызывает уточнение окон до завершения или неподтверждённой попытки.
При успехе возвращается полное проверенное расписание.

В `diagnostics['antenna_windows']` сохраняются состояние уточнения,
история окон, `validated_until_s`, исходный горизонт и максимальный размер
местной сетки. Успешный первый фрагмент не объявляется полной программой.

<!-- example: runnable antenna_window_scheduler -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=2)
intent.scenario.profile.scheduler = 'antenna_windows'
intent.scenario.config['antenna_windows'] = {'window_duration_s': 120}
intent.scenario.config['max_gds_grid_cells'] = 30
project = MissionProject(name='antenna-windows')
project.add_item(intent)
plan = MissionPlanner(project).schedule(intent)
assert plan.status == 'FEASIBLE'
report = plan.diagnostics['antenna_windows']
assert report['status'] == 'REFINED'
assert report['validated_until_s'] == intent.scenario.horizon_s
assert report['max_gds_grid_cells'] <= 30
assert plan.scenario.epoch_utc == intent.scenario.epoch_utc
print('Размер самой большой местной сетки:', report['max_gds_grid_cells'])
```

Для пошаговой работы общего API сначала вызывается
`planner.run_task(intent, task='allocate_antenna_windows', ...)`,
потом `planner.run_task(allocation, task='refine_mission')`.
Следующим входом служит сохранённый `MissionProgress`.
При неудаче остаётся последний подтверждённый фрагмент, а новая попытка
сохраняется отдельно как `last_attempt`.

`AntennaWindowScheduler.repair` требует явное `window_s`.
Остальные параметры — обратная связь, выбранные цели и локальный квант —
соответствуют [общему исправлению L2](../optimization/gds.md).

## Правила повторных посещений

Правило `antenna_visit` хранится среди `config['constraints']` как
`kind='hard'`. Оно выбирает группу источников одним из способов:
`source_ids` либо `sky_pixels` с `nside` и `pixel_ids` HEALPix NESTED/ICRF.

| Поле выражения | Значение |
| --- | --- |
| `min_revisit_s` | Неотрицательный минимум между началами соседних посещений выбранной группы |
| `max_revisit_s` | Положительный максимум такого промежутка |
| `max_consecutive` | Максимальное число подряд идущих сканов выбранного сектора |
| `include_horizon_edges` | Учитывать начало и конец сеанса для максимального промежутка |

В `units` явно задаются `s` для времён и `1` для числа сканов.
В рабочем режиме требуется `approval_state='released'`.
Пределы — политика программы, а не приближение информации Фишера.

`compile_visit_rules(scenario, selected_source_ids=None)` проверяет
правила и определяет принадлежность источников сектору.
`visits_from_actions(actions)` создаёт по одному посещению на сетевой
`science_scan`. `sequence_issues(rules, visits, horizon_s)` выдаёт причины
нарушения, а `schedule_visit_violations(schedule)` учитывает также
полностью исполненную историю после событий.

Промежутки измеряются между началами:

$$
\Delta t_i=t_{i+1,\mathrm{start}}-t_{i,\mathrm{start}}.
$$

Минимум не применяется к виртуальным точкам начала и конца горизонта.
Максимум при `include_horizon_edges=True` применяется и к этим краям.
Ограничение `max_consecutive` считает подряд идущие сканы всей программы,
которые принадлежат выбранному сектору.

<!-- example: runnable antenna_revisit_rule -->
```python
from mission_planner.domain import ConstraintSpec
from mission_planner.plugins.scheduler.antenna.antenna_visit_rules import (
    ScanVisit, compile_visit_rules, sequence_issues,
)
from mission_planner.scenarios.antenna.antennaarray import demo_intent

scene = demo_intent(scan_count=1).scenario
source = scene.config['sources'][0]['source_id']
rule = ConstraintSpec(name='repeat-spacing', kind='hard',
    expression={'kind': 'antenna_visit', 'source_ids': [source], 'min_revisit_s': 60},
    units={'min_revisit_s': 's'})
scene.config['constraints'].append(rule.to_dict())
rules = compile_visit_rules(scene)
visits = [ScanVisit('first', source, 60), ScanVisit('second', source, 100)]
issues = list(sequence_issues(rules, visits, scene.horizon_s))
assert len(issues) == 1 and issues[0]['code'] == 'ANTENNA_REVISIT_MIN'
assert issues[0]['observed']['value'] == 40
```

Пример проверяет именно правило последовательности. Кинематическую
допустимость этих двух заданных посещений он не утверждает.

## Именованные отказы фиксированного прогноза

`failure_catalogue()` возвращает перечень поддерживаемых воздействий.
`compile_failures(scenario, failures, schedule=None, registry=None)`
проверяет параметры и возвращает операции изменения входа.
`apply_failures(schedule, failures)` применяет их **к переданному объекту**,
поэтому для отдельного опыта передавайте собственную копию расписания.
После изменения требуется новая проверка допустимости.

| Тип | Основные поля | Смысл |
| --- | --- | --- |
| `station_outage` | `station_ids`, `at_utc`, `end_utc` | Наблюдения станций недоступны в интервале; привод не объявляется сломанным |
| `weather_station_outage`, `maintenance_window` | Те же поля | Та же временная недоступность наблюдений, с названной причиной |
| `source_unavailable` | `source_ids`, `at_utc`, `end_utc` | Наблюдение источников недоступно |
| `station_degraded_slew` | `station_id` и новые пределы скорости/ускорения | Положительные характеристики движения не лучше исходных |
| `scan_failure` | Ровно один селектор: `scan_ids` либо `goal_ids` | Потеря научного измерения выбранного скана на L4 |
| `rfi_degradation` | `delay_sigma_ps` | Заданный шум задержки не меньше исходного |
| `clock_degradation` | `station_id` и коэффициенты шумов часов | Увеличение объявленных интенсивностей |
| `atmosphere_bad` | `station_id`, `cn_m_minus_one_third` | Увеличение объявленной интенсивности влажной турбулентности |

Погодная недоступность здесь не вычисляет ветровую нагрузку на привод,
а увеличение шума не является полной моделью радиопомех. Часы и атмосфера
используют физические функции [соответствующего раздела](../../physics/astrometry/atmosphere.md).
`data_link_outage` имеет статус `not_modeled`: встроенный антенный расчёт
не содержит транспорта и коррелятора.

Параметры деградации без временного интервала относятся ко всему
рассматриваемому прогнозу. Для изменения привода в конкретный момент
используется событийная операция следующего раздела.

<!-- example: runnable antenna_fixed_forecast_outage -->
```python
from astropy.time import Time, TimeDelta
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.twin.antenna.antenna_failures import apply_failures
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
project = MissionProject(name='antenna-outage')
project.add_item(intent)
planner = MissionPlanner(project)
original = planner.schedule(intent)
before = original.fingerprint()
variant = original.clone()
epoch = Time(intent.scenario.epoch_utc, scale='utc')
apply_failures(variant, [{'type': 'station_outage',
    'station_ids': [intent.scenario.config['stations'][0]['station_id']],
    'at_utc': (epoch + TimeDelta(60, format='sec')).utc.isot + 'Z',
    'end_utc': (epoch + TimeDelta(100, format='sec')).utc.isot + 'Z'}])
checked = planner.check(variant)
assert checked.status == 'INFEASIBLE'
assert original.fingerprint() == before
assert any(v.code == 'STATION_OBSERVATION_UNAVAILABLE' for v in checked.violations)
```

Потери измерений требуют явно выбранного научного генератора с такой
возможностью. [Пример настройки отказов](../../../tutorials/antenna/29_antenna_failures.py)
по умолчанию использует недоступность наблюдений L3. При передаче
подготовленного научного `intent` он показывает `scan_failure` L4.
Научная часть не включается неявно ради проверки списка отказов.

## Оперативное событие: состояние, торможение, новое будущее

Событие отличается от повторного расчёта всей миссии с другими входами.
До события уже есть подтверждённое прошлое, которое требуется сохранить.
Поддерживаются:

| Событие | Поля |
| --- | --- |
| `station_outage` | `at_utc`, `end_utc`, `station_ids` |
| `source_disable` | `at_utc`, `end_utc`, `source_ids` |
| `slew_performance_change` | `at_utc`, `station_id`, новые положительные пределы скорости/ускорения |

`antenna_event_offset(scenario, timestamp)` переводит UTC в SI-секунды
от эпохи, без округления произвольного события на сетку GDS.
`validate_antenna_event(scenario, event)` возвращает `(at_s, updated_scenario)`
после проверки полей; физическое торможение ещё не вычисляется.

### `prepare_antenna_event(schedule, event, release_future_locks=False)`

Функция получает проверенный план, вычисляет состояние каждой антенны
на момент события, применяет будущую конфигурацию и рассчитывает
управляемое торможение. Возвращаются `(draft, receipt)`.

Для оси с текущей скоростью v и доступным модулем замедления A:

$$
T_{\mathrm{stop}}=|v|/A,\qquad
\Delta q=\frac{v|v|}{2A}.
$$

При изменении характеристик используется новое доступное ускорение.
Старая скорость не обрезается новым пределом; фактический выбег сохраняется.
Проверяется, что траектория торможения остаётся внутри механических границ
и привод доступен. Общий `resume_s` — момент окончания торможения всех осей.

Прошлые полные сканы переносятся в историю. Текущий прерванный скан хранится
отдельно с `science_status='not_assessed'`; его полная цель остаётся для
повторного размещения. Прошедшая часть не складывается автоматически
с новой экспозицией без отдельного научного контракта.

Параметр `release_future_locks` явно задаёт политику будущих защит.
По умолчанию зафиксированные действия и блоки сохраняются; прерывание
защищённого блока отклоняется. При `True` защиты будущей части снимаются,
а подтверждённое прошлое остаётся неизменным.

### `repair_antenna_event(draft, receipt, scheduler, window_s=..., goal_ids=None)`

Окно нового поиска начинается не раньше `resume_s`, лежит на сетке
планировщика и внутри исходного горизонта. Прерванные цели включаются
в поиск. Состояние продолжения и история проверяются по содержимому;
самовольная правка прежнего состояния не переносится как подтверждённая.

Общий пользовательский вызов объединяет подготовку и исправление:

```python
planner.run_task(plan, task='apply_antenna_event', event=event,
                 window_s=..., goal_ids=..., release_future_locks=False)
```

`window_s` и `goal_ids` необязательны. Без окна выбирается доступное будущее
после торможения с округлением его начала вверх до сетки. При необходимости
можно отдельно настроить последующий поиск Парето; сам факт события
не делает научные метрики доступными без соответствующего L4.

<!-- example: runnable antenna_event_interrupt_and_repeat -->
```python
from astropy.time import Time, TimeDelta
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.twin.antenna.antenna_execution import execution_checkpoint
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=3)
intent.goals.get('scan-1').windows[0].end_s = 280
project = MissionProject(name='antenna-event-example')
project.add_item(intent)
planner = MissionPlanner(project)
plan = planner.schedule(intent)
plan = planner.check(planner.edit(plan, changes=[{
    'action_id': 'scan-1', 'patch': {'start_s': 180},
}]))
assert plan.status == 'FEASIBLE'
parent_identity = plan.fingerprint()
epoch = Time(plan.scenario.epoch_utc, scale='utc')
event = {'type': 'station_outage',
    'station_ids': [intent.scenario.config['stations'][0]['station_id']],
    'at_utc': (epoch + TimeDelta(185, format='sec')).utc.isot + 'Z',
    'end_utc': (epoch + TimeDelta(195, format='sec')).utc.isot + 'Z'}
continued = planner.run_task(plan, task='apply_antenna_event', event=event)
assert continued.status == 'FEASIBLE'
assert plan.fingerprint() == parent_identity
checkpoint = execution_checkpoint(continued.scenario)
assert len(checkpoint['history']['completed_actions']) == 1
assert len(checkpoint['history']['interrupted_scans']) == 1
assert checkpoint['history']['interrupted_scans'][0]['science_status'] == 'not_assessed'
execution = planner.simulate(continued)
assert execution.success and len(execution.executed_actions) == 3
print('Продолжение разрешено с момента, с:', checkpoint['resume_s'])
```

Два остальных скана вместе с полным повтором прерванного дают три
подтверждённых наблюдения. История хранит также факт прерывания;
он не исчезает от того, что повтор оказался успешным.

Среди ошибок: `ANTENNA_EVENT_TIME_INVALID`, `ANTENNA_EVENT_TARGET_INVALID`,
`ANTENNA_CONTROL_UNAVAILABLE`, `ANTENNA_EVENT_INTERRUPTS_BLOCK`,
`ANTENNA_EVENT_WINDOW_INVALID`, `ANTENNA_HISTORY_MODIFIED`.
Сохранённую вынесенную историю перед прямым чтением загружайте через
`planner.materialize`; общие операции планировщика делают это на своей границе.

Исходники: [оконный планировщик](../../../src/mission_planner/plugins/scheduler/antenna/antenna_windows.py),
[распределение по окнам](../../../src/mission_planner/plugins/outer/antenna/antenna.py),
[физические функции GDS](../../../src/mission_planner/plugins/scheduler/antenna/antenna_callbacks.py),
[посещения](../../../src/mission_planner/plugins/scheduler/antenna/antenna_visit_rules.py),
[отказы](../../../src/mission_planner/plugins/twin/antenna/antenna_failures.py),
[событие и продолжение](../../../src/mission_planner/scenarios/antenna/antenna_events.py).
