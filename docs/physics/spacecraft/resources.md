# Ресурсы аппарата: энергия, память, температура и топливо

Научное наблюдение занимает не только время телескопа. Работающая
аппаратура потребляет электрическую мощность, выделяет тепло и создаёт
данные. Передача освобождает память, но также требует доступного канала
и мощности. Поэтому ресурсы рассчитываются на одной временной оси,
с общими границами включения и выключения действий.

Ресурсный расчёт использует входные параметры и расписание. Он не
вычисляет вместо SOAP движение аппарата. Когда ресурс зависит от
нативной телеметрии, она передаётся отдельно и сохраняет своё происхождение.

## `solar_array_power(...)` — мощность солнечной батареи на шине

```python
solar_array_power(
    irradiance_w_m2, *, area_m2, efficiency_bol,
    degradation_fraction, bus_efficiency,
)
```

Функция возвращает мощность в ваттах:

$$
P_{\mathrm{solar}}=E A\eta_{\mathrm{BOL}}(1-d)\eta_{\mathrm{bus}}.
$$

| Аргумент | Смысл |
| --- | --- |
| `irradiance_w_m2` | Падающая на плоскость элементов облучённость, Вт/м², неотрицательная |
| `area_m2` | Положительная рабочая площадь, м² |
| `efficiency_bol` | Начальный КПД элементов, от 0 исключительно до 1 включительно |
| `degradation_fraction` | Потерянная доля эффективности, от 0 до 1 |
| `bus_efficiency` | КПД доставки мощности на шину, от 0 исключительно до 1 включительно |

`degradation_fraction=0.3` означает сохранение 70% исходной эффективности.
Расстояние до Солнца, затенение и угол падения эта функция не вычисляет.
Вход E должен уже соответствовать выбранной постановке освещения.

<!-- example: runnable solar_power -->
```python
from mission_planner.physics.spacecraft.solar import solar_array_power

power = solar_array_power(
    1000.0, area_m2=2.0, efficiency_bol=0.25,
    degradation_fraction=0.2, bus_efficiency=0.9,
)
assert abs(power - 360.0) < 1e-12
```

В сценарной конфигурации можно использовать готовый профиль мощности
на шине либо описание солнечной батареи. Одновременная подстановка
двух независимых источников одной и той же выработки не нужна.
Неверные входы или переполнение результата дают `SOLAR_INPUT_INVALID`.

## Электрический баланс

Обычная нагрузка состоит из фоновой мощности, форматтера и дополнительных
потребителей активных действий:

$$
P_{\mathrm{load}}=P_{\mathrm{base}}+P_{\mathrm{formatter}}
                    +\sum_{a\ \mathrm{active}}P_a.
$$

Если для отказа задан полный профиль нагрузки, он используется целиком:
обычные слагаемые не добавляются к нему второй раз. Заряд Q в ампер-часах
изменяется при заданном постоянном напряжении шины U:

$$
\frac{dQ}{dt}=\frac{\eta_c(P_{\mathrm{solar}}-P_{\mathrm{load}})}{3600U}
\quad\text{при избытке мощности},
$$

$$
\frac{dQ}{dt}=\frac{P_{\mathrm{solar}}-P_{\mathrm{load}}}{3600U\eta_d}
\quad\text{при дефиците мощности}.
$$

Множитель 3600 переводит секунды в часы. Верхняя граница заряда
ограничивается ёмкостью; избыточная выработка учитывается как
`curtailed_energy_j`. Достижение критического уровня или нарушение
объявленного резерва записывается отдельно. Недопустимый расчётный
разряд не следует интерпретировать как физически разрешённый режим.

Это модель баланса заряда с заданным напряжением и КПД. Она не моделирует
сама по себе электрохимию, зависимость напряжения от состояния заряда
или температурное старение аккумулятора.

## `piecewise_value(profile, time_s)` — инженерный профиль

Входной профиль — список записей `start_s`, `end_s`, `value`.
Интервалы полуоткрытые: значение действует при

$$
t_{\mathrm{start}}\leq t<t_{\mathrm{end}}.
$$

В момент запроса должно существовать ровно одно значение.
Пробелы и наложения не заменяются нулевой нагрузкой или экстраполяцией;
возникает `PHYSICAL_INPUT_MISSING`.

<!-- example: runnable piecewise_load -->
```python
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import piecewise_value

load = [
    {'start_s': 0.0, 'end_s': 5.0, 'value': 100.0},
    {'start_s': 5.0, 'end_s': 10.0, 'value': 200.0},
]
assert piecewise_value(load, 4.0) == 100.0
assert piecewise_value(load, 5.0) == 200.0
```

## `resource_intervals(horizon_s, quantum_s, event_edges)`

Функция объединяет регулярную сетку с моментами событий и возвращает
последовательность пар `(start_s, end_s)`. Поэтому короткое включение
потребителя не теряется только из-за того, что оно оказалось между
регулярными узлами.

<!-- example: runnable resource_time_intervals -->
```python
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import resource_intervals

intervals = list(resource_intervals(10.0, 4.0, [3.0, 7.0]))
assert intervals == [(0.0, 3.0), (3.0, 4.0), (4.0, 7.0), (7.0, 8.0), (8.0, 10.0)]
```

Регулярная сетка не материализуется целиком. Список событий и собираемая
пользователем телеметрия, однако, всё равно занимают память. Этот механизм
не является обещанием постоянной памяти для всего расчёта.

## Тепловой узел

Температура рассчитывается для одного обобщённого узла с заданной
теплоёмкостью. Используется баланс

$$
C_T\frac{dT}{dt}=P_{\mathrm{heat}}
 -\epsilon\sigma A_r(T^4-T_{\mathrm{sink}}^4),
$$

$$
P_{\mathrm{heat}}=f_{\mathrm{heat}}P_{\mathrm{load}}+P_{\mathrm{external}}.
$$

`C_T` задаётся в Дж/К, площадь радиатора `A_r` — в м², температуры — в К,
мощности — в Вт. В реализации используется постоянная
Стефана–Больцмана. Это не температурная карта всего аппарата. Температура
такого узла также не заменяет отдельное условие доступности криогенного
контура приёмника.

### `validate_thermal(scenario)`

Функция проверяет `scenario.config['resources']['thermal']` и возвращает
это описание. Нужны начальная и предельные температуры, температура
окружения, теплоёмкость, излучательная способность, площадь радиатора,
внешняя тепловая мощность, доля электрической мощности, численный допуск
и максимальный шаг.

В учебном сценарии отсутствующая модель возвращает `None`; температура
при этом не становится нулевой. Вне учебного режима тепловые входы
обязательны. Начальная температура вне рабочего диапазона сохраняется
как физическое нарушение, а не скрывается исправлением входа.

### `thermal_interval(initial, heat_w, configuration, duration_s)`

Функция интегрирует интервал с постоянными коэффициентами и тепловой мощностью.
Для нелинейного излучения применяется RK4 с сравнением полного шага и двух
половинных. `tolerance_k` задаёт численную ошибку температуры, `max_step_s` —
максимальный шаг. Эти параметры не являются инженерным запасом температуры.

Результат содержит конечную `temperature_k`, список `crossings` и интервалы
`violations`. Пересечение предела локализуется аналитически при отсутствии
излучения, иначе — последовательным уточнением времени с тем же интегратором.

<!-- example: runnable thermal_limit_crossing -->
```python
import math
from mission_planner.plugins.twin.spacecraft.spacecraft_thermal import thermal_interval

configuration = {
    'heat_capacity_j_k': 1000.0, 'emissivity': 0.0,
    'radiator_area_m2': 0.0, 'sink_temperature_k': 0.0,
    'min_temperature_k': 290.0, 'max_temperature_k': 305.0,
    'tolerance_k': 1e-8, 'max_step_s': 1.0,
}
# Изолированный узел: T(t) = 300 + 100*t/1000.
result = thermal_interval(300.0, 100.0, configuration, 100.0)
assert math.isclose(result['temperature_k'], 310.0)
assert math.isclose(result['crossings'][0]['time_offset_s'], 50.0)
assert result['violations']
```

## Память и передача

Для каждой группы памяти учитываются поступление и фактическое удаление
данных при передаче:

$$
\frac{dM_g}{dt}=R_{\mathrm{record},g}-R_{\mathrm{sent},g}.
$$

Скорость записи берётся из явно описанных цифровых потоков — см.
[`recording_rates`](../instrumentation/receivers.md). Номинальная скорость
линии связи не означает, что весь её ресурс использован: нужны доступный
контакт, данные в памяти и согласованная схема каналов.

### `unique_downlink_rate(channels_bps, mode)`

Вход — положительные скорости каналов в бит/с. Для `independent`
возвращается их сумма, делённая на восемь. Для `duplicate` каждый канал
несёт одну и ту же полную копию потока, поэтому темп уникальных данных
ограничен самым медленным каналом:

$$
R_{\mathrm{independent}}=\frac{\sum_k b_k}{8},\qquad
R_{\mathrm{duplicate}}=\frac{\min_k b_k}{8}.
$$

<!-- example: runnable unique_link_capacity -->
```python
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import unique_downlink_rate

assert unique_downlink_rate([80.0, 160.0], 'independent') == 30.0
assert unique_downlink_rate([80.0, 160.0], 'duplicate') == 10.0
```

Результат измеряется в байтах/с. Формула дублирования не предназначена
для произвольного частичного пересечения двух наборов данных.
Учёт уникальных продуктов и времени получения описан отдельно
[в модели доставки](../../L4_science/data_transport/delivery.md).

## Топливо

Если заданы явные расходы активных действий, баланс имеет вид

$$
m(t+\Delta t)=m(t)-\Delta t\sum_a \dot m_a.
$$

Расход задаётся в кг/с и не может быть отрицательным. Если доступна
соответствующая нативная история SOAP, остаток топлива берётся из неё;
явный профиль не прибавляется второй раз. В результате сохраняется
`propellant_source`. Отсутствующее подтверждённое значение нельзя
интерпретировать как нулевой расход.

## `spacecraft_resource_trace(schedule, ...)` — совместный расчёт

```python
spacecraft_resource_trace(
    schedule, *, failed_downlinks=(), native_telemetry=None,
    retain_trace=True, sample_sink=None, violation_sink=None,
    max_violation_records=None, control_check=None,
)
```

Обязательный вход — `ScheduleCandidate` с ресурсной конфигурацией.
Функция возвращает тройку `(violations, trace, final_state)`:

| Результат | Содержание |
| --- | --- |
| `violations` | Объекты `Violation` с наблюдаемой величиной, пределом, временем и причинными действиями |
| `trace` | Строки согласованного ресурсного расчёта по временным интервалам |
| `final_state` | Последнее состояние, сведения о данных и сводка количества отсчётов/нарушений |

В строке `start_s` — начало интервала, `time_s` — его конец. Значения
`battery_charge_ah`, `storage_used_bytes`, `temperature_k`, `propellant_kg`
описывают состояние. Поля `load_w`, `solar_w` и `formatter_power_w`
позволяют проследить, откуда получился электрический баланс.

<!-- example: runnable spacecraft_resource_balance -->
```python
from mission_planner.domain import Action, ScheduleCandidate
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace

intent = demo_intent(exposure_s=3.0, scan_count=1)
goal = intent.goals.get_items()[0]
action = Action(
    name='point', goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
    start_s=goal.windows[0].start_s, duration_s=goal.duration_s,
    resources=goal.resources, parameters=goal.parameters,
)
plan = ScheduleCandidate(
    name='resources-only', scenario=intent.scenario, goals=intent.goals, actions=[action],
)
violations, trace, final = spacecraft_resource_trace(plan)
assert not violations
assert trace
print(final['battery_charge_ah'], final['temperature_k'])
```

Пример вызывает ресурсный расчёт учебной конфигурации; он не исполняет
движение аппарата через SOAP. Для полной проверки используется
[`MissionPlanner.evaluate`](../../architecture/API.md).

При `retain_trace=False` строки не собираются в возвращаемый список.
`sample_sink` получает копию каждой строки, `violation_sink` — объект
нарушения. `max_violation_records` ограничивает возвращаемую страницу
нарушений, но полные счётчики остаются в `resource_trace_summary`.
Поэтому ограниченную страницу нельзя считать полным перечнем событий.

<!-- example: runnable streamed_resource_balance -->
```python
from mission_planner.domain import Action, ScheduleCandidate
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import spacecraft_resource_trace

intent = demo_intent(exposure_s=3.0, scan_count=1)
goal = intent.goals.get_items()[0]
plan = ScheduleCandidate(
    name='streamed-resources', scenario=intent.scenario, goals=intent.goals,
    actions=[Action(name='point', goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                    start_s=goal.windows[0].start_s, duration_s=goal.duration_s,
                    resources=goal.resources, parameters=goal.parameters)],
)
summary = {'samples': 0}
def receive(row):
    summary['samples'] += 1

violations, trace, final = spacecraft_resource_trace(plan, retain_trace=False, sample_sink=receive)
assert trace == []
assert summary['samples'] == final['resource_trace_summary']['samples']
```

[Мощность солнечной батареи](../../../src/mission_planner/physics/spacecraft/solar.py)
· [Ресурсный расчёт](../../../src/mission_planner/plugins/twin/spacecraft/spacecraft_resources.py)
· [Тепловая модель](../../../src/mission_planner/plugins/twin/spacecraft/spacecraft_thermal.py).
