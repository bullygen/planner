# Признаки состояния аппарата

Состояние аппарата объединяет движение, ориентацию и ресурсы. Для обучения
это уже заданные начальные условия либо сведения из выполненного L3.
Преобразователь признаков не интегрирует орбиту, не вычисляет нагрев и не
восстанавливает расход топлива по длительности команды. Такие расчёты
выполняют соответствующие физические модули.

`SpacecraftTrainingDomain` используется сценариями `spacecraft` и `svlbi`.
Он вызывает `state_features(configuration)` для начального состояния и
`telemetry_features(configuration, row)` для одной записи исполнения.
Единицы входов SOAP приведены в [описании внешнего API](../../external_modules/SOAP.md).

## `state_features(configuration)` — явно заданное состояние

`configuration` — словарь `scenario.config`. Ресурсы читаются из `resources`,
орбита и ориентация — из `soap_payload['spacecraft']`.
Возвращается словарь только доступных признаков:

| Поле признаков | Исходное поле и единица |
| --- | --- |
| `battery_charge_ah` | `battery.initial_charge_ah`, А·ч |
| `battery_reserve_margin_ah` | Заряд сверх `battery.reserve_ah`, А·ч |
| `memory_free_bytes` | Суммарная свободная ёмкость `storage`, байты |
| `temperature_k` | `thermal.initial_temperature_k`, К |
| `propellant_kg` | `initial_propellant_kg`, кг |
| `quaternion_0` … `quaternion_3` | `quaternion` в порядке `[w, x, y, z]`, безразмерные компоненты |
| `angular_velocity_0` … `angular_velocity_2` | `angular_velocity`, рад/с |
| `position_km_0` … `position_km_2` | Первые три компоненты `state_vector`, км |
| `velocity_km_s_0` … `velocity_km_s_2` | Последние три компоненты `state_vector`, км/с |

Запас заряда и свободная память получаются простыми разностями заданных
начальных величин:

$$
\Delta Q=Q_0-Q_{\mathrm{reserve}},\qquad
M_{\mathrm{free}}=\sum_i C_i-\sum_i U_i.
$$

Это не прогноз расхода. Суммарная свободная память также не гарантирует,
что конкретная запись поместится на выбранном накопителе: распределение по
устройствам сохраняется в исходной конфигурации и проверяется ресурсной моделью.
Отсутствующий раздел не создаёт нулевой физический параметр.

Функция читает уже подготовленные входы. Она не нормирует кватернион,
не проверяет всю допустимость ресурса и не дополняет неполный payload
геометрией аппарата. Для запуска SOAP используется полная валидация его API.

<!-- example: runnable spacecraft_training_initial_features -->
```python
from mission_planner.plugins.training.graph_transformer.environment.spacecraft.features import state_features

# Небольшой пример чтения чисел, не полный вход для физического запуска.
configuration = {
    'resources': {
        'battery': {'initial_charge_ah': 80., 'reserve_ah': 20.},
        'storage': {'capacity_bytes': [1000, 2000], 'initial_used_bytes': [100, 200]},
        'initial_propellant_kg': 5.5,
    },
    'soap_payload': {'spacecraft': {
        'quaternion': [1., 0., 0., 0.],
        'angular_velocity': [.001, 0., 0.],
        'state_vector': [7000., 0., 0., 0., 7.5, 0.],
    }},
}
features = state_features(configuration)
assert features['battery_reserve_margin_ah'] == 60.
assert features['memory_free_bytes'] == 2700
assert features['velocity_km_s_1'] == 7.5
assert 'temperature_k' not in features
assert state_features({}) == {}
```

## `telemetry_features(configuration, row)` — чтение исполненного состояния

Функция получает один уже рассчитанный отсчёт. Явные `omega_x`, `omega_y`,
`omega_z` SOAP переводятся в `angular_velocity_0`, `angular_velocity_1`,
`angular_velocity_2` без изменения единиц: рад/с. Конечный ноль является
известной нулевой скоростью. Отсутствующая, логическая или неконечная
компонента не становится измерением скорости.

Если в строке есть хотя бы одно поле `omega_*`, отсутствующие компоненты
не восстанавливаются из других каналов. Для строки, где таких полей вообще
нет, поддерживается преобразование момента корпуса `ang_x/y/z` при трёх
положительных конечных главных моментах инерции `inertia_tensor`:

$$
H_i=I_i\omega_i,\qquad \omega_i=\frac{H_i}{I_i}.
$$

Здесь момент корпуса выражен в Н·м·с, инерция — в кг·м², скорость — в рад/с.
Это преобразование заданного канала в главных осях корпуса, а не модель
динамики и не расчёт скорости по моментам маховиков. Если нужной инерции
или полного набора моментов нет, преобразование не выполняется.
Явное каноническое поле `angular_velocity_i` в строке имеет приоритет
над значением из `omega_*` или из этого преобразования.

<!-- example: runnable spacecraft_training_explicit_rates -->
```python
from mission_planner.plugins.training.graph_transformer.environment.spacecraft.features import telemetry_features

features = telemetry_features({}, {'omega_x': .01, 'omega_y': -.02, 'omega_z': 0.})
assert [features[f'angular_velocity_{i}'] for i in range(3)] == [.01, -.02, 0.]

configuration = {'soap_payload': {'spacecraft': {'inertia_tensor': [2., 3., 4.]}}}
row = {'omega_x': .01, 'omega_y': None,
       'ang_x': 2., 'ang_y': 6., 'ang_z': 12.}
partial = telemetry_features(configuration, row)
assert partial['angular_velocity_0'] == .01
assert 'angular_velocity_1' not in partial and 'angular_velocity_2' not in partial
```

Другие поддерживаемые каналы:

| Вход строки | Выход |
| --- | --- |
| `quat_w`, `quat_x`, `quat_y`, `quat_z` | Четыре компоненты кватерниона; читаются при наличии полного набора |
| `coord_x`, `coord_y`, `coord_z` | Положение в км; читается полный вектор |
| `vel_x`, `vel_y`, `vel_z` | Скорость в км/с; читается полный вектор |
| Имена из `STATE_FEATURES` | Явно переданные канонические значения, кроме `None` |
| `rw_` с числовым суффиксом | Конечные числовые моменты маховиков, из которых получается максимум модулей |

Полные наборы орбитальных/кватернионных каналов переписывают одноимённые
канонические компоненты. Это правило чтения представлений одной величины;
передаваемые дубли должны быть согласованы. Сам преобразователь не исправляет
противоречащую телеметрию.

Скаляр маховиков вычисляется как

$$
h_{\max}=\max_i|h_i|.
$$

Он показывает наибольший модуль полученного момента в Н·м·с, но не полный
вектор момента системы маховиков и не запас до насыщения. Для этих величин
нужны оси и пределы соответствующей модели. Если ни одного пригодного `rw_i`
нет, новый максимум не вычисляется. Поля вроде `rw_x` не входят в этот набор.

<!-- example: runnable spacecraft_training_momenta_and_units -->
```python
from mission_planner.plugins.training.graph_transformer.environment.spacecraft.features import telemetry_features

configuration = {'soap_payload': {'spacecraft': {'inertia_tensor': [2., 3., 4.]}}}
row = {'ang_x': 2., 'ang_y': 6., 'ang_z': 12.,
       'rw_1': -2., 'rw_2': 4., 'rw_x': 100.}
features = telemetry_features(configuration, row)
assert [features[f'angular_velocity_{i}'] for i in range(3)] == [1., 2., 3.]
assert features['wheel_momentum_max_nms'] == 4.
assert telemetry_features({}, {'ang_x': 2., 'ang_y': 6., 'ang_z': 12.}) == {}
```

## Отсутствующие значения и время

Общий `prefix_state` принимает только конечные числовые признаки и сохраняет
рядом признак наличия. Пара `[0., 0.]` в тензоре означает отсутствие значения;
`[0., 1.]` означает известный ноль. Такая запись не должна превращаться
в физическую метку нулевого расхода или нулевой ошибки.

Состояние префикса использует доступные отсчёты не позже его времени.
Пропущенные динамические величины не интегрируются этим преобразователем;
для нового физического состояния требуется расчёт L3. Исходные числа,
измеренные признаки и научные метки имеют разные источники и сохраняют
их в учебном наборе.

[Исполнение аппарата](../../L3_simulator/spacecraft/simulator.md) описывает реальный
расчёт и проверку ресурсов, [подготовка данных](../DATA.md) — включение
полученных состояний в эпизоды. Исходник преобразований —
[features.py](../../../src/mission_planner/plugins/training/graph_transformer/environment/spacecraft/features.py).

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
