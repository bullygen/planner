# Аппарат: физическое исполнение и пригодность наблюдений

`SoapTwin` связывает расписание с реальным расчётом SOAP через внешний
`SoapAdapter`. Затем он проверяет орбиту, ориентацию, маховики, геометрию
и ресурсные балансы. На выходе получается `TwinRunResult`: подтверждённые
научные действия, телеметрия, конечное состояние и причины отказа.
Научные измерения и их оценивание выполняются отдельно на L4.

Это соединительный модуль сценариев `spacecraft` и `svlbi`.
Физическая динамика аппарата принадлежит SOAP. Модель наземного привода
использует свой [антенный исполнитель](../antenna/simulator.md).

## Как запустить из блокнота

В обычном приложении выбранный исполнитель вызывается через
`MissionPlanner.simulate(plan, seed=...)`. План должен быть проверен,
а его содержимое — соответствовать сохранённому подтверждению.
Изменённое вручную расписание требует новой проверки.

<!-- example: runnable spacecraft_execution_result -->
```python
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent

intent = demo_intent(exposure_s=3, scan_count=1)
project = MissionProject(name='spacecraft-execution')
project.add_item(intent)
planner = MissionPlanner(project)
plan = planner.check(planner.schedule(intent))
assert plan.status == 'FEASIBLE'
execution = planner.simulate(plan, seed=42)
assert execution.success
requested = {goal.name for goal in intent.goals.get_items()
             if goal.parameters.get('produces_observations')}
assert requested <= {action.goal_id for action in execution.executed_actions}
print('Подтверждённые цели:', [action.goal_id for action in execution.executed_actions])
print('Моменты маховиков, Н·м·с:', execution.final_state['wheel_momenta_nms'])
print('Заряд АКБ, А·ч:', execution.final_state['resources']['battery_charge_ah'])
```

Пример использует настоящую SOAP и короткие учебные входы. Построение
расписания с динамическими проверками тоже может обращаться к SOAP;
одна операция пользователя не обязательно равна одному запуску вычислителя.
Подробности установки и сырых выходов — в [SoapAdapter API](../../external_modules/SOAP.md).

## `SoapTwin` и `simulate_nominal`

### Прибор как участник общего эксперимента

У аппарата и установленного на нём приёмника разные имена, но одна ориентация
носителя. Объявление прибора позволяет записать наблюдение именно приёмником,
связать его с этой ориентацией и передать его мощность и цифровой поток
существующим ресурсным моделям. Оно не создаёт вторую независимо движущуюся
копию аппарата.

```python
from mission_planner.scenarios.spacecraft.system_program import attach_observing_instrument

instrument_input = attach_observing_instrument(
    intent, instrument_id='receiver', title='Приёмник',
    position_m=[0., 0., 0.], quaternion_wxyz=[1., 0., 0., 0.],
    observation_contract=contract,
)
```

Здесь `intent` — подготовленный вход аппарата, `contract` — контракт
[обычного наблюдения](../../L2_scheduler/spacecraft/observations.md), включая
`instrument.additional_power_w`, ресурсы, полосы и потоки записи. Функция
возвращает копию входа и сохраняет объявление в `config.system_instruments`;
исходный объект не меняется. Динамику она не запускает и массу/геометрию SOAP
за вас не пересчитывает: эти входы должны уже описывать вашу аппаратуру.

Положение задано в метрах в системе корпуса. Единичный кватернион `wxyz`
поворачивает оси прибора в систему корпуса. Оптическая ось этого контракта —
локальная X, опорная ось для крена — локальная Z. Подготовка сверяет ось X
с `orientation.telescope_axis_body`, а при объявленной опорной оси корпуса
сверяет также её. Кватернионы противоположного знака описывают тот же поворот.

Текущий путь использует опорную точку аппарата и принимает только явно заданное
нулевое смещение. Ненулевое не заменяется нулём: возникает
`SYSTEM_INSTRUMENT_OFFSET_UNSUPPORTED`. Для него нужна модель положения
центра прибора, в том числе для последующего научного расчёта.

Описатель входа выдаёт объект `instrument:receiver` с ролью `instrument` и
`state_owner_id='spacecraft'`. В общем составе ему назначают свой ID и
размещение на соответствующем носителе. Поза в составе должна совпадать
с закреплённым входом. Новые цели создаются из общих наблюдений, а не из
прежнего списка `intent.goals`. При нескольких аппаратах координатор передаёт
одно время наблюдения всем участникам, сохраняя их отдельные состояния.

Поддерживаются атомарные `point`-наблюдения одного прибора на один локальный
контракт без отдельных калибровочных целей. Служебные блоки, старые решения
и ограничения прежней программы не переносятся молча. Для короткого
интеграционного опыта `sandbox=True` входа разрешает экспозицию от двух секунд;
в обычном конструкторе точечного наблюдения остаётся диапазон 20–60 минут.
Цифровой поток — модель объёма записи, а научные данные создаёт отдельный L4.
Полный пример сборки — [12_system_instrument.py](../../../tutorials/spacecraft/12_system_instrument.py).

Фиксированное бортовое расписание можно повторно исполнить с
[допуском наземного приёмника](storage.md#когда-наземная-станция-разрешает-передачу).
`SoapTwin.with_inputs` принимает словарь ID станций и сохранённых допусков;
обычный `planner.check(..., inputs=...)` разрешает эти ссылки из проекта.
Ограничение контакта управляет бортовым потоком и сохраняется в результате
ресурсной модели. Общая программа также подготавливает `transfers` и
пересчитывает эту связку для кандидатов единого расписания; пример —
[наблюдение, downlink и наземный скан](../../../tutorials/scenarios/09_system_downlink.py).

### Создание и вызов исполнителя

```python
SoapTwin(simulator=None, *, artifact_store=None, project_id=None)
twin.simulate_nominal(schedule, seed=42)
```

`simulator` — внутренний исполнитель библиотеки `soap_adapter`, если его
нужно передать явно. Без него модуль лениво выбирает стандартную установку
SOAP и каталог научных данных. `artifact_store` и `project_id` нужны для
чтения сохранённых орбитальных входов проекта.

Создание класса не запускает симулятор. Метод `simulate_nominal` получает
`ScheduleCandidate`; результат имеет тип `TwinRunResult`.
Он последовательно выполняет следующие действия:

1. Проверяет актуальность расписания, привязанный паспорт, параметры
   маховиков, батареи, тепла, приборов и программы.
2. Копирует `scenario.config['soap_payload']`, задаёт эпоху и горизонт
   сценария и формирует команды адаптера.
3. Вызывает `SoapAdapter`, читает орбитальную и динамическую телеметрию,
   проверяет полноту её временного покрытия.
4. Рассчитывает геометрические ограничения, связь и общие ресурсные балансы.
5. Проверяет наведение и пригодность действий, зависимости калибровок
   и восстановления после разгрузки.
6. Формирует итог, обратную связь и сводные показатели исполнения.

`seed` сохраняется в происхождении расчёта; сам по себе он не добавляет
случайные отказы. Для них используются явно выбранные модели событий
и отдельные экспериментальные постановки.

### Основные входы сценария

| Поле `scenario.config` | Назначение |
| --- | --- |
| `soap_payload` | Начальная физическая модель SOAP |
| `soap_timeout_s` | Предел реального времени одного вызова адаптера |
| `wheel_momentum_limits_nms` | Пределы отдельных роторов, Н·м·с |
| `orientation` | Оси прибора и ограничения геометрических направлений |
| `resources` | Батарея, выработка и нагрузка, память, тепло, топливо и связь |
| `parameter_registry`, `parameter_registry_binding` | Паспорт и его связь с существующими полями, если паспорт подключён |
| `prepared_orbit` | Сохранённый орбитальный вход, если выбран такой способ задания |

Паспорт не заменяет автоматически физические поля конфигурации. Расхождение
связанного значения отклоняется до использования модели. Системы единиц
SOAP и ресурсы описаны в [паспортах](../../physics/parameters.md),
[ресурсной физике](../../physics/spacecraft/resources.md) и
[ориентации](../../physics/spacecraft/orientation.md).

## `action_sequence(schedule)` — перевод действий в команды

Функция сортирует действия по началу, проверяет контракт прибора и читает
`action.parameters['soap']`. Поддерживаются следующие отображения:

| `soap.kind` | Дополнительные поля | Результат |
| --- | --- | --- |
| `stop` | Не нужны | `SoapAction.stop` |
| `scan` | `velocity_rad_s` | `SoapAction.scan` |
| `slew` | `quaternion_wxyz` | `SoapAction.slew` |
| `dump` | Не нужны | `SoapAction.dump` |
| `none` | Не нужны | Действие остаётся в ресурсном расписании, но не создаёт команды ориентации |

Отсутствующее отображение не угадывается по названию цели:
возникает `ROUTINE_ADAPTER_MISSING`. Длительность `slew` берётся из
размещённого действия, а не вычисляется по углу внутри этой функции.

<!-- example: runnable spacecraft_action_mapping -->
```python
from mission_planner.domain import Action, ScheduleCandidate
from mission_planner.plugins.twin.spacecraft.soap_twin import action_sequence
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent

intent = demo_intent(exposure_s=3, scan_count=1)
goal = intent.goals.get_items()[0]
action = Action(name='scheduled-point', goal_id=goal.name, kind=goal.kind,
    target_id=goal.target_id, start_s=goal.windows[0].start_s,
    duration_s=goal.duration_s, resources=goal.resources, parameters=goal.parameters)
plan = ScheduleCandidate(name='mapping-only', scenario=intent.scenario,
    goals=intent.goals, actions=[action])
commands = action_sequence(plan)
assert len(commands) == 1 and commands[0].kind == 'stop'
assert commands[0].start_s == action.start_s
assert commands[0].duration_s == action.duration_s
```

Это проверка преобразования команд. Сам `ScheduleCandidate` в примере
ещё не проверен на физическое исполнение.

## `telemetry_rows(result, epoch)` и временное покрытие

Функция получает `SimulationResult` адаптера и исходную эпоху.
Она читает его файлы потоком, но возвращает полный список строк в памяти.
Строки орбиты имеют `table='ephemeris'`, динамические строки —
`table='telemetry'`. Поле `time_s` вычисляется как разность временной метки
и эпохи в секундах. В строках орбиты проверяются координаты и нормировка
кватерниона.

`native_trace_coverage(rows, horizon_s, output_step_s)` проверяет начало,
конец и внутренние промежутки обеих таблиц. Орбита должна начинаться
в нуле; динамическая телеметрия может начинаться с первого шага вывода.
Обе таблицы должны доходить до горизонта, времена строго возрастают,
пропуски не превышают объявленного шага вывода.

Допуск сравнения времён — одна микросекунда, связанная с разбором меток.
Это не физический запас точности управления. Нарушение полноты даёт
`SOAP_TRACE_INCOMPLETE` и не подтверждает расчёт в целом.

<!-- example: runnable spacecraft_trace_coverage -->
```python
from runpy import run_path
from soap_adapter import SoapAction
from mission_planner.plugins.twin.spacecraft.soap_twin import telemetry_rows
from mission_planner.plugins.twin.spacecraft.spacecraft_trace_contract import native_trace_coverage

helper = run_path('tutorials/spacecraft/soap/06_short_example.py')
with helper['temporary_adapter'](with_inputs=True) as adapter:
    payload = helper['sample_payload']()
    raw = adapter.propagate(payload, actions=[SoapAction.stop(0, 3)], timeout_seconds=15)
    assert raw.ok
    rows = telemetry_rows(raw, payload['simulation']['start_time'])
    assert not native_trace_coverage(rows, horizon_s=3, output_step_s=1)
    assert {row['table'] for row in rows} == {'ephemeris', 'telemetry'}
    print('Число прочитанных строк:', len(rows))
```

В `TwinRunResult.telemetry` дополнительно находятся ресурсные строки.
Для отдельной работы с ними удобно использовать
`feedback.resource_profiles`: там собран именно ресурсный ряд.
Не считайте весь объединённый список одной таблицей с одинаковыми полями.

## Проверка наведения и маховиков

Для научного действия требуются `target_quaternion_wxyz` и
`pointing_tolerance_rad`. Для постоянного наведения используется одна
целевая ориентация; для заданной траектории — её интерполяция между
объявленными опорными кватернионами.

Угловая ошибка нормированных кватернионов выражается как

$$
\varepsilon_q(t)=2\arccos\left(|q_{\mathrm{ref}}(t)\cdot q_{\mathrm{actual}}(t)|\right).
$$

Проверяется превышение допуска на выходных отсчётах. Знак кватерниона
не меняет ориентацию благодаря модулю скалярного произведения. Если
`pointing_at_end=True`, используется последний доступный отсчёт интервала.
Для обычного наблюдения проверяются отсчёты всего интервала; единственного
состояния недостаточно. Шаг вывода должен позволять проверить наблюдение
заявленной длительности.

При `scan_spacecraft` также проверяются компоненты настоящей угловой
скорости SOAP относительно `max_angular_rate_rad_s`. Расчёт не заменяет
её производной между редкими кватернионами.

Для каждого ротора вычисляется собственный запас:

$$
m_i(t)=H_{i,\max}-|H_i(t)|.
$$

`H_i` берётся из `rw_i` нативной телеметрии. Превышение даёт
`WHEEL_SATURATION`, отсутствие нужного канала — `TELEMETRY_MISSING`.
Малый суммарный момент аппарата не доказывает достаточного запаса
каждого отдельного ротора.

Достаточная сетка вывода нужна для всех таких проверок. Они не утверждают
непрерывной допустимости между отсчётами. Ошибки геометрии, энергии,
памяти и топлива могут дополнительно исключить научное действие даже
при хорошем наведении.

## `pointing_reference` и контракт прибора

```python
pointing_reference(parameters, duration_s)
InstrumentAdapter.validate(action)
```

`pointing_reference` возвращает функцию требуемой ориентации по времени
от начала действия. Если задан только `target_quaternion_wxyz`, ориентация
постоянна. Если есть `attitude_trajectory`, нужны строго возрастающие
`offset_s` от нуля до полной длительности и соответствующие единичные
`quaternion_wxyz`. Между опорами используется кратчайшее сферическое
вращение с постоянной угловой скоростью; экстраполяции нет.

Траектория описывает **задание** системе управления. Её вычисление не
подменяет фактическую ориентацию SOAP.

<!-- example: runnable pointing_reference_interpolation -->
```python
import math
from mission_planner.plugins.twin.spacecraft.spacecraft_instrument import pointing_reference

angle = 0.1
parameters = {'target_quaternion_wxyz': [1, 0, 0, 0],
    'pointing_tolerance_rad': 1e-4,
    'attitude_trajectory': {
        'offset_s': [0, 10],
        'quaternion_wxyz': [[1, 0, 0, 0], [math.cos(angle/2), 0, 0, math.sin(angle/2)]],
    }}
reference = pointing_reference(parameters, duration_s=10)
assert math.isclose(reference(5).magnitude(), 0.05)
```

Пример проверяет геометрическую функцию задания, без исполнения режима.
Полный контракт `scan_spacecraft` требует собственных условий: длительность
более часа, ненулевую заданную угловую скорость, траекторию и положительные
пределы скорости. Поэтому короткая интерполяция в примере сама по себе
не является допустимой научной целью такого вида.

Для `scan_bkna` корпус удерживается SOAP, а прибор описан отдельным
контрактом длительности, ресурсов и геометрии поля. Собственная динамика
механизма БКНА этим модулем не рассчитывается. `cooling_recovery` отклоняется
с `COOLING_RECOVERY_UNSUPPORTED`: состояние криосистемы не восстанавливается
одной командой ориентации.

## Ресурсный расчёт и отдельная сводка балансов

`spacecraft_resource_trace` использует общую ось времени для питания,
заряда, температуры, записи, передачи и топлива. Он получает нативную
телеметрию там, где она нужна ресурсу. Неудавшаяся связь исключается из
отправки данных, но сама по себе не уничтожает уже записанные наблюдения.
Формулы, параметры и обычный возвращаемый ряд описаны в
[физике ресурсов](../../physics/spacecraft/resources.md).

Для длинного расчёта отдельный интерфейс позволяет передавать отсчёты
сразу потребителю:

```python
SpacecraftResourceLedger(
    *, max_violation_records=128,
    required_coverage=('energy', 'thermal', 'storage', 'downlink', 'propellant'),
)
ledger.evaluate(
    schedule, *, sample_sink=None, violation_sink=None, control_check=None,
    native_telemetry=None, failed_downlinks=(),
)
```

Он доступен также через `SoapTwin.resource_ledger(...)`.
`sample_sink` получает очередную ресурсную строку, `violation_sink` —
словарь нарушения, `control_check` проверяет отмену. Сам сборщик не
накапливает весь временной ряд; если вызывающий код добавляет строки
в список, этот список хранит уже он.

`required_coverage` перечисляет нужные составляющие. Допустимы `energy`,
`thermal`, `storage`, `downlink`, `propellant`, `data_lineage`.
Неизвестная требуемая составляющая даёт `UNKNOWN`, а не успешную проверку
по оставшимся ресурсам. Передать сведения о топливе из другой физической
модели вместо отсутствующей телеметрии нельзя без явной постановки.

Результат `ResourceLedgerReport` содержит `status`, `final_state`,
`summary`, `coverage`, `units` и ограниченный список `violations`.
Число сохранённых сообщений ограничивается `max_violation_records`,
но итоговый счётчик и функция `violation_sink` учитывают все нарушения.
`to_dict()` сохраняет область проверки `resource_balance`: она не
превращается в подтверждение динамики аппарата.

Помимо поэтапных ограничений проверяются суммарные тождества:

$$
E_{\mathrm{solar}}-E_{\mathrm{load}}-E_{\mathrm{curtailed}}
 -E_{\mathrm{loss}}-\Delta E_{\mathrm{battery}}=0,
$$

$$
M_{\mathrm{initial}}+M_{\mathrm{recorded}}-M_{\mathrm{delivered}}
 -M_{\mathrm{lost}}-M_{\mathrm{final}}=0.
$$

Энергия выражена в джоулях, объём — в байтах. Численный допуск и невязка
сохраняются в `summary['conservation_checks']`; этот допуск не является
допуском реальной аппаратуры.

Интерфейс сводки требует явную `additional_power_w` каждого действия.
Если её нет, он возвращает `UNKNOWN` с `missing_action_power` до расчёта.
Следующий пример сначала сохраняет эту неопределённость, затем задаёт
учебную дополнительную мощность 20 Вт:

<!-- example: runnable spacecraft_resource_ledger -->
```python
from mission_planner.domain import Action, ScheduleCandidate
from mission_planner.plugins.twin.spacecraft.spacecraft_ledger import SpacecraftResourceLedger
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent

intent = demo_intent(exposure_s=3, scan_count=1)
goal = intent.goals.get_items()[0]
action = Action(name='resource-point', goal_id=goal.name, kind=goal.kind,
    target_id=goal.target_id, start_s=goal.windows[0].start_s, duration_s=goal.duration_s,
    resources=goal.resources, parameters=goal.parameters)
plan = ScheduleCandidate(name='resource-ledger-example', scenario=intent.scenario,
    goals=intent.goals, actions=[action])
ledger = SpacecraftResourceLedger()
unknown = ledger.evaluate(plan)
assert unknown.status == 'UNKNOWN'
assert unknown.summary['missing_action_power'] == [action.name]

plan.actions[0].parameters['additional_power_w'] = 20.0
rows = []
report = ledger.evaluate(plan, sample_sink=rows.append)
assert report.status == 'VALID'
assert report.summary['conservation_checks']['energy']['passed']
assert report.summary['conservation_checks']['storage']['passed']
assert report.summary['retained_samples'] == 0
print('Ресурсных интервалов:', len(rows))
print('Область проверки:', report.to_dict()['model_fidelity'])
```

Здесь проверен баланс заданного расписания с учебными коэффициентами,
без запуска SOAP. Полное исполнение проверяется отдельно первым примером
главы. Происхождение записанных и доставленных интервалов раскрыто в
[учёте данных накопителей](storage.md).

## `SoapTransitionOracle.probe(...)` — проба конечного наведения

```python
SoapTransitionOracle(simulator=None).probe(
    payload, prefix, quaternion_wxyz, *, start_s, duration_grid_s,
    tolerance_rad, timeout_s, cancelled=None,
)
```

`prefix` — список завершившихся к `start_s` команд `SoapAction`.
`duration_grid_s` — непустой список положительных сроков в секундах;
повторы удаляются, сроки пробуются по возрастанию. При ненулевом `start_s`
сначала рассчитывается полный префикс до этой границы и проверяется его
конечная ориентация. При начале в нуле используется объявленная начальная
ориентация входа. Если цель уже достигнута в пределах допуска, проверяется
команда удержания `stop`; иначе — `slew`.

Для каждого срока адаптер заново исполняет префикс и выбранную команду
от исходной эпохи до конца этой пробы. Состояние из предварительного расчёта
не подставляется вместо исходного состояния аппарата. Даже при совпавшей
начальной ориентации успех требует подтверждённого конечного состояния SOAP.

Проверяются успех SOAP и угловая ошибка последнего состояния относительно
заданного единичного кватерниона. Первый подходящий срок возвращается
как `duration_s`. Среди полей результата:

| Поле | Значение |
| --- | --- |
| `feasible` | Подтверждено ли конечное наведение этой пробой |
| `search_complete` | Завершён ли заявленный поиск по срокам либо найден допустимый срок |
| `status` | Исход расчёта: успех, исчерпание сроков, отмена или неподтверждённое вычисление |
| `pointing_error_rad` | Ошибка последней ориентации, если удалось её определить |
| `command_kind` | Команда успешной пробы `stop` или `slew`; для отвергнутых проб находится в `tried` |
| `initial_attitude_source`, `initial_pointing_error_rad` | Откуда получена ориентация на начало команды и её ошибка |
| `prefix_result` | Результат предварительного расчёта, если начало команды ненулевое |
| `result` | Полный результат адаптера для выбранной успешной пробы |
| `check_level` | `native_endpoint_pointing` |
| `physical_transition_confirmed` | `False`: эта функция не проверяет все условия перехода L2 |

Последнее различие принципиально: конечный кватернион не подтверждает
энергетический запас, температуру, пределы каждого маховика или безопасную
геометрию на всём пути. Полный переход оценивает связка L2 с `SoapTwin`.

Если ни один проверенный срок не подходит, вывод относится к **заданной
сетке сроков**, а не ко всем возможным длительностям. Тайм-аут, отмена или
неполный выход не считаются доказанной физической невозможностью.

Минимальная проба задаёт исходную ориентацию как цель и проверяет только
конечное наведение. Это короткий пример интерфейса, а не измерение времени
существенного разворота аппарата:

<!-- example: runnable native_endpoint_probe -->
```python
from runpy import run_path
from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTransitionOracle

helper = run_path('tutorials/spacecraft/soap/06_short_example.py')
with helper['temporary_adapter'](with_inputs=True) as adapter:
    payload = helper['sample_payload']()
    oracle = SoapTransitionOracle(simulator=adapter.simulator)
    answer = oracle.probe(payload, [], payload['spacecraft']['quaternion'],
        start_s=0, duration_grid_s=[1, 2, 3], tolerance_rad=1e-4, timeout_s=15)
    assert answer['status'] == 'SUCCESS' and answer['feasible']
    assert answer['command_kind'] == 'stop'
    assert answer['check_level'] == 'native_endpoint_pointing'
    assert not answer['physical_transition_confirmed']
    print('Исход пробы:', answer['status'])
    print('Поиск по срокам завершён:', answer['search_complete'])
```

## Длительности, повтор и сведения о происхождении

`action_duration_feedback(schedule, native)` сопоставляет отчёт SOAP о
перенаведениях с действиями расписания. Возвращаются нарушения, предложения
новых длительностей и список нативных измерений. Если вычисленный срок
длиннее выделенного, предложение округляется вверх на сетку L2 и попадает
в `feedback.realized_durations`.

Сообщённая длительность неуспешного манёвра может быть **требуемой**,
а не успешно исполненной. Отсутствие отчёта не заменяется временем
из расписания. Поисковое исправление использует эту информацию, но
исправленный план всё равно проверяется заново.

`recheck_full_plan(schedule, seed=42)` выполняет полный расчёт; при
подключённом сохранении результатов повторных входов оно отключается
для этого итогового вызова. `transition_cache_identity(scenario)`
описывает физические входы повторно используемой пробы. Смысл такого
повторного использования — совпадение запроса, установки и научных файлов,
а не продолжение интегратора из внутренней памяти.

`provenance_inputs()` описывает используемую установку,
`scenario_provenance_inputs(scenario)` — внешние входы конкретного сценария.
Эти методы читают сведения и файлы, не создавая новую орбиту.
`capabilities()` объединяет свойства исполнителя и внешнего адаптера.
`bind_run_control(control)` подключает сигналы остановки и проверки
вычислительного бюджета.

## Что означает итоговый `TwinRunResult`

`success=True` требует отсутствия обнаруженных нарушений всей выбранной
цепочки. При отказе сохраняются причины и доступные данные.
`executed_actions` — отобранные пригодные научные и связанные служебные
действия, включая нужные калибровки и подтверждённое восстановление.
Это не полный журнал всех строк команд SOAP: перенаведения, удержания
и операции передачи представлены также в расписании, отчёте команд
и ресурсных данных.

`final_state` содержит итог SOAP, `resources`, моменты отдельных маховиков,
угловую скорость и при наличии сведения о разгрузках. В `feedback`
лежат нарушения, ресурсные ряды и требуемые длительности. `provenance`
связывает результат с конкретным вызовом адаптера и измерениями переходов.
`applicability` сохраняет границы модели и выходной сетки.

Если условие процедуры требует прекращения, проверяется рассчитанный
прогноз и публикуется только префикс до обнаруженного события.
После него действия исключаются из научной стадии. Это отсечка
пакетного прогноза: она не моделирует автоматически торможение и не
создаёт внутренний снимок контроллера. Факт выполнения полного вызова
SOAP до обнаружения условия сохраняется в происхождении.

Наблюдение может быть исключено из-за `OBSERVATION_NOT_EXECUTED`,
`POINTING_NOT_CONFIRMED`, `WHEEL_SATURATION`, неполного временного покрытия,
ресурсного нарушения или неисполненной зависимости. Для диагностики
читайте код, время, затронутые действия и наблюдаемую величину, а не
только общий флаг `success`.

Исходники: [исполнитель и проба перехода](../../../src/mission_planner/plugins/twin/spacecraft/soap_twin.py),
[контракт прибора](../../../src/mission_planner/plugins/twin/spacecraft/spacecraft_instrument.py),
[покрытие телеметрии](../../../src/mission_planner/plugins/twin/spacecraft/spacecraft_trace_contract.py),
[ресурсная сводка](../../../src/mission_planner/plugins/twin/spacecraft/spacecraft_ledger.py),
[обратная связь по переходам](../../../src/mission_planner/plugins/twin/spacecraft/spacecraft_transition.py).
