# Наземная сеть: движение осей, слежение и исполнение сканов

Во время наблюдения источник продолжает двигаться по местному небу.
Поэтому готовность антенны нельзя описать только последними азимутом
и высотой: нужны также скорости осей и источник текущего слежения.
Следующее перенаведение должно соединить это состояние с положением
**и скоростью** нового источника в момент захвата.

`AntennaTwin` реализует такую кинематическую модель для сценария
`antennaarray`. Она находится в предметном коде планировщика.
Моделируются жёсткие оси с пределами скорости и ускорения, механические
границы, заданное время стабилизации и идеальное слежение. Упругость
конструкции и ошибка сервопривода не рассчитываются. Часовые и атмосферные
ошибки измерений относятся к [научному уровню ПВЗ](../../L4_science/astrometry/eop.md).

## `AntennaTwin.simulate_nominal(schedule, seed=42)`

Вход — проверенный `ScheduleCandidate`. Подтверждение проверки должно
соответствовать его текущему содержимому; после ручной правки нужен
новый `check`. В общем API используется `planner.simulate(plan, seed=...)`.
Результат — `TwinRunResult` с выполненными сканами, состояниями станций,
трассой и нарушениями.

`seed` сохраняется в происхождении. Номинальная кинематика детерминирована;
смена зерна сама по себе не добавляет шум или случайную поломку.

<!-- example: runnable antenna_nominal_execution -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
project = MissionProject(name='antenna-execution')
project.add_item(intent)
planner = MissionPlanner(project)
plan = planner.schedule(intent)
assert plan.status == 'FEASIBLE'
execution = planner.simulate(plan)
assert execution.success
assert len(execution.executed_actions) == 1
assert len(execution.telemetry) == 3
for station_id, state in execution.final_state.items():
    print(station_id, state['az_deg'], state['el_deg'],
          state['az_velocity_deg_s'], state['el_velocity_deg_s'])
```

В примере три станции исполняют один общий скан. Их три строки трассы
не являются тремя отдельными сканами. Научные задержки не генерируются:
фабрика `demo_intent` по умолчанию создаёт задачу расписания и механики.

## `antenna_trace(schedule)` — причинный проход по станции за станцией

### Сопровождение движущегося аппарата

Действие `receive` использует одну станцию и траекторию движущейся цели.
Она передаётся через именованный дополнительный вход `check`/`simulate`:
ключ совпадает с `target_id`, значение — имя сохранённой таблицы проекта.
После проверки повторять ссылку при `simulate` не требуется. Изменение
таблицы требует новой проверки. Путь одинаков для Python и HTTP-очереди.

Вычислитель не восстанавливает орбиту по одной точке и не превращает аппарат
в неподвижный источник. Он читает [положения и скорости](../../physics/spacecraft/trajectory.md)
и рассчитывает геометрическое направление от станции. Состояние приводов
между `science_scan` и `receive` сохраняется; два отдельных состояния одной
антенны не создаются. Диапазон длительности научного скана к контакту не относится.

Для движущейся цели требуется явный `visibility_numerics.angular_speed_bound_rad_s`.
Прежний запас для неподвижных ICRF-источников не подставляется автоматически.
Если уже между соседними отсчётами наблюдаемая средняя скорость превышает
заданную границу, возникает отказ. Прохождение этой проверки не доказывает
саму границу на всех промежуточных временах: оценка видимости остаётся условной
на объявленный предел.

У концов таблицы нельзя запрашивать неизвестные положения до начала или после
конца. Поэтому для производных используются односторонние пятиузловые формулы.
Внутри покрытия сохраняются центральные формулы. Оценка численной ошибки
первой производной сравнивает шаги с делителем 15, второй у односторонней
границы — с делителем 7. Эти оценки не являются погрешностью исходной орбиты.

Динамическое движение сохраняет идентичность своего входа в трассе. При чтении
состояния внутри такого участка `forecast_state_reader(..., trajectories=...)`
и `antenna_state_at(..., trajectories=...)` требуют ту же таблицу; отсутствие
данных не заменяется неподвижным направлением.

Пример [14_spacecraft_tracking.py](../../../tutorials/antenna/14_spacecraft_tracking.py)
выполняет SOAP и механическое сопровождение. Он не рассчитывает принятые байты,
радиотехнический бюджет и задержки распространения. Полное согласование
передачи и бортовых накопителей этим действием не подменяется.
Чтобы результат этого сопровождения управлял бортовым потоком, используется
[допуск приёмника](../spacecraft/storage.md#когда-наземная-станция-разрешает-передачу).
Он связывает точные контакты с версией бортового плана и явной ёмкостью станции;
сам `AntennaTwin` не вычисляет переданные байты.

### Последовательное исполнение программы

Функция возвращает `(violations, trace, states, executed_actions)`.
Она пересчитывает последовательность от исходного состояния либо от
подтверждённой точки продолжения после события. Служебные записи `slew`,
`idle`, `settle` не исполняются независимо от научных действий: физический
переход выводится из последовательности наблюдений.

Для каждого скана проверяются источник, число и состав участников,
перенаведение каждой антенны, доступность, видимость и слежение до конца.
Только когда **все заявленные участники** проходят проверку, скан добавляется
в выполненные, а новые состояния и строки трассы фиксируются.
При отказе отдельной станции этот скан не превращается автоматически
в успешное наблюдение меньшей сетью. Выбор нового состава — задача L1/L2.

Основной режим требует не менее трёх станций. Двухстанционный режим
разрешается отдельно через `legacy_two_station_mode=True`; это не
обещание достаточного ранга обратной задачи ПВЗ.

## Входы станции и состояние привода

| Поле станции | Смысл и единица |
| --- | --- |
| `station_id` | Уникальный идентификатор |
| `ecef_m` | Три земные координаты, м |
| `initial_state` | Начальные `az_deg`, `el_deg` и, если нужны, скорости осей |
| `az_limits_deg`, `el_limits_deg` | Механические пределы углов, градусы |
| `max_az_speed_deg_s`, `max_el_speed_deg_s` | Положительные пределы скорости, градусы/с |
| `az_acceleration_deg_s2`, `el_acceleration_deg_s2` | Положительные пределы модуля ускорения, градусы/с² |
| `settle_s` | Неотрицательное дополнительное время после захвата источника, с |
| `min_elevation_deg`, `horizon_mask_deg` | Нижняя граница наблюдения и местная маска горизонта |
| `available`, `unavailable` | Работоспособность движения и интервалы его недоступности |
| `enabled`, `observation_unavailable` | Доступность именно наблюдений |
| `tracking_numerics`, `visibility_numerics` | Настройки численных проверок |

Точное представление маски горизонта описано в
[физическом API антенны](../../physics/antenna/motion.md).
Угловые координаты источников задаются в радианах ICRF, координаты привода
— в градусах. Преобразование времени и координат использует
[общую астрометрию](../../physics/astrometry/coordinates.md) с явно заданными ПВЗ.

`initial_drive_state(station)` возвращает копию начального состояния
с `ready_s=0`, накопленным путём и счётчиком длинных перенаведений.
Отсутствующий накопленный путь считается начальным нулевым счётчиком;
явно заданный путь должен быть конечным и неотрицательным. Потребляющие
функции используют нулевую начальную скорость только как заявленное
начальное состояние покоя, если скорость не передана.

В процессе расчёта состояние содержит `az_deg`, `el_deg`,
`az_velocity_deg_s`, `el_velocity_deg_s`, `ready_s`,
`tracking_source_id`, `cumulative_slew_deg` и `long_slew_count`.
После скана скорость слежения сохраняется, а не обнуляется.

## Захват движущегося источника

```python
transition(station, state, source, epoch, start_s, eop)
transition_state(movement, elapsed_s)
```

`eop` — тройка координат полюса в радианах и UT1−UTC в секундах.
`start_s` и `elapsed_s` выражены в секундах. `state` должен соответствовать
началу рассматриваемого движения.

Для каждой оси строится движение с ограничениями скорости и ускорения,
соединяющее текущее положение/скорость с требуемыми в момент захвата.
Длительность определяется совместно с движением источника:

$$
t_{\mathrm{acq}}=\max\left(
T_{\mathrm{az}}(q_{\mathrm{az}}(t_0+t_{\mathrm{acq}}),
                v_{\mathrm{az}}(t_0+t_{\mathrm{acq}})),
T_{\mathrm{el}}(q_{\mathrm{el}}(t_0+t_{\mathrm{acq}}),
                v_{\mathrm{el}}(t_0+t_{\mathrm{acq}}))\right).
$$

Здесь зависимости начального состояния и пределов в T для краткости
не выписаны. Обе оси синхронизируются к одному времени захвата через
`axis_motion_at_duration`. Время стабилизации проходит уже в режиме
слежения:

$$
T_{\mathrm{transition}}=t_{\mathrm{acq}}+T_{\mathrm{settle}}.
$$

Если итерация не подтверждает длительность, возникает
`TRANSITION_NOT_CONVERGED`; неизвестное время не заменяется нижней
кинематической оценкой. Неравномерность приводов и физический путь осей
описаны в [модели одной оси](../../physics/antenna/motion.md).

Результат `transition` содержит `duration_s`, `acquisition_s`, `settle_s`,
конечные углы и скорости, `angular_path_deg`, записи `axis_motion` обеих осей
и контекст `tracking`. `transition_state` вычисляет промежуточное состояние
по этой записи и возвращает фазу `slew`, `settle` или `ready`.
Время вне интервала даёт `MOTION_TIME_RANGE`.

<!-- example: runnable antenna_acquisition_and_tracking -->
```python
from mission_planner.physics.antenna.antenna import initial_drive_state, transition, transition_state
from mission_planner.physics.astrometry.geometry import eop_values
from mission_planner.scenarios.antenna.antennaarray import demo_intent

scene = demo_intent(scan_count=1).scenario
station, source = scene.config['stations'][0], scene.config['sources'][0]
movement = transition(station, initial_drive_state(station), source,
    scene.epoch_utc, 0, eop_values(scene.config))
assert movement['duration_s'] == movement['acquisition_s'] + station['settle_s']
acquired = transition_state(movement, movement['acquisition_s'])
assert acquired['phase'] == 'settle'
assert any(abs(acquired[axis + '_velocity_deg_s']) > 0 for axis in ('az', 'el'))
print('Захват и стабилизация, с:', movement['acquisition_s'], movement['settle_s'])
```

## `tracking_state`, `track_until`, `advance_drive_state`

`tracking_state(station, source, epoch, time_s, eop, reference_az_deg=None)`
вычисляет положение и численные производные идеального слежения.
Используются центральные пятиузловые формулы четвёртого порядка:

$$
q'(t)\approx\frac{q(t-2h)-8q(t-h)+8q(t+h)-q(t+2h)}{12h},
$$

$$
q''(t)\approx\frac{-q(t-2h)+16q(t-h)-30q(t)+16q(t+h)-q(t+2h)}{12h^2}.
$$

Расчёты на шагах h и h/2 сравниваются; оценка ошибки равна модулю
их разности, делённому на 15. Это оценка численной производной, а не
ошибки астрометрии или реального сервопривода. Скорость и ускорение вместе
с этой оценкой должны укладываться в пределы осей.

Настройки `tracking_numerics`: `step_s`, `velocity_atol_deg_s`,
`acceleration_atol_deg_s2`, `rtol`, `path_step_s`. Значения положительны.
По умолчанию шаг производной 1 с, абсолютные допуски по скорости и ускорению
по одной десятимиллионной в соответствующих единицах, относительный допуск
одна стотысячная, шаг проверки пути 5 с.

`track_until(station, source, epoch, begin_s, end_s, eop, reference_az_deg=...)`
проводит непрерывную ветвь азимута через весь интервал и возвращает конечное
состояние. Проверяются угол, скорость и ускорение на выбранной сетке.
Выход за механическую границу с последующим возвратом не становится
допустимым только из-за подходящей последней точки.

`advance_drive_state(station, state, sources, epoch, time_s, eop)`
продолжает слежение за ранее выбранным источником либо покой. Если источник
слежения не задан, а начальные скорости ненулевые, свободный промежуток
не трактуется как мгновенная остановка: требуется явная команда движения,
иначе возникает `DRIVE_IDLE_COMMAND_REQUIRED`.

`wrap_target(current_deg, target_deg, limits)` выбирает ближайшую
механически допустимую ветвь азимута:

$$
a_{\mathrm{target}}+360^\circ k\in[a_{\min},a_{\max}].
$$

<!-- example: runnable antenna_azimuth_branch -->
```python
from mission_planner.physics.antenna.antenna import wrap_target

assert wrap_target(350, 10, [-180, 540]) == 370
assert wrap_target(350, 10, [0, 360]) == 10
```

Во втором случае короткий переход через 360° недоступен из-за механического
ограничения. Во время непрерывного слежения разрешённая ветвь не меняется
скачком для обхода этого ограничения.

## Видимость и доступность

```python
available(station, begin_s, end_s)
observing_available(record, begin_s, end_s)
visibility(source, station, epoch, start, end, eop, *, step_s=5, retain_samples=True)
```

`available` проверяет доступность управления движением на всём интервале
перенаведения, стабилизации и наблюдения. `observing_available` использует
`enabled` и `observation_unavailable` и применяется только к интервалу
наблюдения станции или источника.

<!-- example: runnable antenna_observation_outage_keeps_drive -->
```python
from mission_planner.physics.antenna.antenna import available, observing_available

station = {'available': True, 'observation_unavailable': [[20.0, 30.0]]}
assert available(station, 0, 35)
assert not observing_available(station, 25, 26)
assert observing_available(station, 30, 35)
```

Недоступность наблюдений в таком входе не выключает привод.
Если управление действительно недоступно, это другой вход модели;
управляемое торможение нельзя приписать отказавшему приводу.

`visibility` проверяет высоту источника над постоянным минимумом и
периодической маской `horizon_mask_deg`. Между узлами учитывается заданная
верхняя граница скорости изменения направления Ω. Для ближайшего узла
соседний участок покрывается сферической областью радиуса

$$
\rho=\Omega\,\Delta t_{\mathrm{neighbour}}/2.
$$

По ней оценивается нижний запас над препятствиями. Это **условная**
проверка: она опирается на корректность переданного предела скорости.
`visibility_numerics.angular_speed_bound_rad_s` по умолчанию равен
0,000074 рад/с — принятой области применения для неподвижных каталожных
ICRF-источников. Это не универсальная константа для любого объекта неба.

Результат содержит `visible`, `elevation_margin_deg`, `sample_count`,
`times_s`, `az_el_deg` и описание проверки. Отрицательная консервативная
граница означает, что видимость не подтверждена этой проверкой; она
не всегда доказывает реальное пересечение препятствия между узлами.
Шаг можно уточнять в пределах вычислительного бюджета.

При `retain_samples=False` диагностические списки не сохраняются,
но весь интервал проверяется. Большие сохраняемые списки ограничиваются
`visibility_numerics.memory_budget_bytes` и бюджетом задачи.

<!-- example: runnable antenna_visibility_without_saved_samples -->
```python
from mission_planner.physics.antenna.antenna import visibility
from mission_planner.physics.astrometry.geometry import eop_values
from mission_planner.scenarios.antenna.antennaarray import demo_intent

scene = demo_intent(scan_count=1).scenario
view = visibility(scene.config['sources'][0], scene.config['stations'][0],
    scene.epoch_utc, 60, 85, eop_values(scene.config), step_s=5, retain_samples=False)
assert view['visible']
assert view['times_s'] == [] and view['az_el_deg'] == []
assert view['sample_count'] == 6
assert view['verification'] == 'spherical_cap_conditional_on_angular_speed_bound'
print('Нижний запас над горизонтом, градусы:', view['elevation_margin_deg'])
```

## Трасса, итоговые состояния и стоимость движения

Трасса содержит одну строку на станцию каждого подтверждённого скана.

| Поле строки | Значение |
| --- | --- |
| `action_id`, `station_id`, `source_id` | Скан, станция и источник |
| `time_s`, `end_s` | Начало и конец скана |
| `slew_start_s`, `slew_duration_s` | Начало и длительность предшествующего перехода со стабилизацией |
| `entry_state`, `movement` | Исходное состояние и полные параметры движения осей |
| `az_deg`, `el_deg`, скорости осей | Состояние **на конец** скана |
| `elevation_margin_deg` | Проверенный нижний запас видимости |
| `slew_path_deg` | Суммарный путь осей при захвате нового источника |
| `cumulative_slew_deg` | Накопленный путь с учётом заданной предыстории |
| `long_slew_count` | Счётчик завершённых длинных перенаведений либо `None` |

Углы строки нельзя считать точечным измерением в `time_s`: эта метка
обозначает начало скана, а сохранённые углы относятся к его концу.
Для промежуточных состояний используется функция следующего раздела.

`execution.final_state` — последние подтверждённые состояния станций.
Их `ready_s` может различаться, если станции участвовали в разных последних
сканах. Это не автоматическое приведение всех станций к концу горизонта.

`long_slew_threshold_deg` задаёт, какой путь считать длинным. При отсутствии
порога счётчик неизвестен. Он увеличивается после завершения захвата,
если суммарный путь обеих осей достиг порога. Стабилизация, слежение и
торможение при событии не создают новое перенаведение. Это определение
учётного показателя, а не модель износа механизма.

`MinimumSlew().summarize(execution)` сворачивает готовую успешную трассу.
Для скана i с участниками k:

$$
T_i^{\mathrm{network}}=\max_k T_{ik},\qquad
T_{\max}=\max_i T_i^{\mathrm{network}},\qquad
T_{\mathrm{sum}}=\sum_i T_i^{\mathrm{network}}.
$$

Также суммируются пути обеих осей всех участвующих станций.
Показатели `max_network_slew_time_s`, `total_network_slew_time_s` и
`total_slew_path_deg` уже включены в `TwinRunResult.metrics` при успешном
исполнении. При неуспехе они остаются `None`: неисполненная программа
не ранжируется как дешёвая из-за отсутствующих движений.

Путь в градусах не является механической работой. Без модели моментов
и потребления нельзя переводить его в джоули или срок службы привода.

## `antenna_state_at(schedule, at_s)` — состояние в выбранный момент

Входом служит план с актуальным подтверждением динамики и неизменённой
трассой `continuous-tracking-v3`. Метод возвращает словарь со `states`
всех станций, временем и сведениями о происхождении снимка. Внутри
перенаведения используются исходные профили осей, при слежении — та же
астрометрическая модель. Длительности не укорачиваются ради точки запроса.

Состояния содержат фазу, углы, скорости, активный скан и накопленные
счётчики. После события доступна также фаза торможения. Если нужное время
лежит в прошлом предыдущей отсечки, читать его нужно в родительской версии.

<!-- example: runnable antenna_intermediate_state -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.twin.antenna.antenna_state import antenna_state_at
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
project = MissionProject(name='antenna-state')
project.add_item(intent)
plan = MissionPlanner(project).schedule(intent)
original = plan.fingerprint()
row = plan.state_trace[0]
instant = row['slew_start_s'] + row['movement']['acquisition_s'] / 2
snapshot = antenna_state_at(plan, instant)
state = snapshot['states'][row['station_id']]
assert state['phase'] == 'slew'
assert state['time_s'] == instant
assert plan.fingerprint() == original
print('Состояние внутри перенаведения:', state['az_deg'], state['az_velocity_deg_s'])
```

`forecast_state_reader(schedule, trace)` используется внутри исполнения
для чтения собственной рассчитанной трассы. Он не присваивает исходному
плану статус подтверждённого и не создаёт историю продолжения.

## Число доступных станций

`network_availability(scenario, begin_s=0, include_intervals=True)`
считает весь подключённый пул станций независимо от состава конкретного
скана. Проверяются доступность управления и наблюдений, но не видимость
источника, кинематика или ранг ПВЗ. Границы интервалов вычисляются по
событиям доступности, без регулярной временной сетки.

Резерв по числу участников определяется как

$$
R(t)=N_{\mathrm{available}}(t)-N_{\min}.
$$

Неотрицательный резерв означает лишь достаточное число станций.
Резерв хотя бы одна станция необходим для сохранения этого числа после
одного отказа, но не гарантирует возможность наблюдать выбранный источник
или восстановить научную программу.

<!-- example: runnable antenna_network_count_reserve -->
```python
from mission_planner.physics.antenna.antenna_network import network_availability
from mission_planner.scenarios.antenna.antennaarray import demo_intent

scene = demo_intent(scan_count=1).scenario
scene.config['stations'][0]['observation_unavailable'] = [[60, 90]]
report = network_availability(scene)
assert report['minimum_available_stations'] == 2
assert report['structural_redundancy'] == -1
assert report['insufficient_stations_duration_s'] == 30
assert not report['n_minus_one_count_condition']
print(report['intervals'])
```

Поле `structural_redundancy` в сводке — минимум по времени,
`bottleneck_duration_s` — время с резервом меньше единицы,
`insufficient_stations_duration_s` — время с отрицательным резервом.
Перекрывающиеся запреты одной станции не вычитают её несколько раз.

## Отказы и продолжение после события

Именованные отказы L3/L4 объявляет `failure_catalogue()`. Доступны
недоступность наблюдений станции или источника, изменение характеристик
движения, отказ отдельного измерения, увеличение ошибок задержки,
часов или атмосферы. Их поля и слой применения описаны в
[антенном расписании](../../L2_scheduler/antenna/network.md).

Изменение фиксированного прогноза и оперативное продолжение — разные
операции. Для продолжения используется подтверждённое состояние на момент
события, физическое управляемое торможение и новая задача для будущего.
Функции `execution_checkpoint` и `completed_history_actions` проверяют
сохранённую историю и возвращают только полностью завершённые прошлые сканы.
Прерванный скан не становится измерением с выдуманной частичной точностью.

Если условие процедуры прерывает прогноз, L3 публикует состояния на
отсечке с фактическими скоростями. Сама отсечка не означает торможение.
Управляемая остановка выполняется отдельной сценарной операцией при
доступном приводе; её алгоритм и пример приведены в главе L2.

Среди диагностических причин: `SLEW_TOO_LONG`, `VISIBILITY`,
`TRACKING_DRIVE_LIMIT`, `DRIVE_PATH_LIMIT`, `TRACKING_DERIVATIVE_UNCONFIRMED`,
`SOURCE_UNAVAILABLE`, `STATION_UNAVAILABLE`, `STATION_OBSERVATION_UNAVAILABLE`.
Они сохраняют время и ID затронутого скана. Физическая пригодность и
статистическая точность измерений остаются разными результатами.

Исходники: [исполнение сети](../../../src/mission_planner/plugins/twin/antenna/antennaarray.py),
[двухосевое движение и слежение](../../../src/mission_planner/physics/antenna/antenna.py),
[состояние на отсечке](../../../src/mission_planner/plugins/twin/antenna/antenna_state.py),
[резерв сети](../../../src/mission_planner/physics/antenna/antenna_network.py),
[счётчик перенаведений](../../../src/mission_planner/physics/antenna/antenna_counters.py).
