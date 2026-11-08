# Признаки состояния антенной сети

Учебная модель получает статическое описание целей и станций, а при выборе
очередного действия — компактное состояние программы. Эти части имеют разный
смысл. Начальные азимуты, высоты и скорости осей относятся к узлам станций
в графе задачи; общие признаки состояния описывают время и доступные
сведения об исполнении. Признаки не заменяют расчёт наведения и видимости.

Для сети используются две функции: `state_features(configuration)` читает
входную конфигурацию, `telemetry_features(row)` читает одну готовую запись
L3. Они не запускают цифровой двойник и не добавляют аппарату или антенне
свойства другого физического объекта.

## `state_features(configuration)` — начальное состояние

Аргумент — словарь `scenario.config` с валидным списком `stations`.
Возвращаются два поля:

| Поле | Источник и единица |
| --- | --- |
| `elapsed_s` | `antenna_execution.resume_s`, по умолчанию 0; секунды от эпохи задачи |
| `available_resource_fraction` | Доля станций с флагом `available`; безразмерная величина |

Если у станции нет поля `available`, оно трактуется как `True`.
Для непустой сети вычисляется

$$
f_{\mathrm{available}}=\frac{1}{N}\sum_{i=1}^{N}\mathbf{1}(\mathrm{available}_i).
$$

Для пустого списка функция возвращает нулевую долю. Это соглашение API,
а не подтверждение пригодности пустой сети для наблюдений. Поле показывает
флаги конфигурации; оно не вычисляет видимость источника, время наведения
или доступность станции на всём будущем интервале.

`resume_s` сохраняет время исходного состояния при продолжении программы.
Проверку его конечности и принадлежности горизонту выполняет общий
`prefix_state`. Отсутствие поля означает начало в нуле; явно некорректное
значение не должно обозначать новую эпоху.

<!-- example: runnable antenna_training_initial_features -->
```python
from mission_planner.plugins.training.graph_transformer.environment.antenna.features import state_features

configuration = {
    'stations': [{'available': True}, {'available': False}, {}],
    'antenna_execution': {'resume_s': 12.},
}
features = state_features(configuration)
assert features == {'elapsed_s': 12., 'available_resource_fraction': 2 / 3}
assert 'battery_charge_ah' not in features
```

## `telemetry_features(row)` — сведения из одной записи L3

Функция переносит только явно присутствующие, не равные `None` поля
`available_resource_fraction` и `elevation_margin_deg`. Единицы последнего —
градусы. Сама функция не пересчитывает координаты и не определяет запас
по текущему времени; она читает выданное двойником значение.

В обычной записи антенного исполнения запас относится к проверке видимости
данного источника на данной станции и интервале скана. Преобразователь не
вычисляет минимум по всем станциям сети. Общий `prefix_state` обрабатывает
отсчёты по времени и обновляет именованные признаки; при нескольких строках
одного времени значение из более поздней строки заменяет предыдущее.
Для анализа каждой станции используйте исходные строки телеметрии и их
`station_id`, а не один общий скаляр состояния сети.

<!-- example: runnable antenna_training_telemetry_fields -->
```python
from mission_planner.plugins.training.graph_transformer.environment.antenna.features import telemetry_features

row = {'time_s': 30., 'station_id': 'station-a', 'elevation_margin_deg': 4.,
       'available_resource_fraction': None, 'battery_charge_ah': 90.}
assert telemetry_features(row) == {'elevation_margin_deg': 4.}
assert telemetry_features({'time_s': 30.}) == {}
```

Здесь число заряда в постороннем поле не становится признаком антенны.
Набор допустимых каналов задаёт предметный адаптер. Неизвестный запас
по высоте не заменяется нулём: нулевой запас имел бы другой физический смысл.

## Как признаки попадают в общий вектор

`initial_state(scenario)` и `measured_state(scenario, row)` выбирают
установленный `AntennaTrainingDomain`. Затем `prefix_state` объединяет
доступные сведения со временем, остатком горизонта и долей выбранных целей.
Для каждого признака в `STATE_FEATURES` идут два числа: значение и признак
наличия. Неизвестная величина кодируется парой `[0., 0.]`, известный ноль —
парой `[0., 1.]`. Поэтому технический ноль массива не следует читать
как физическое измерение без соседнего признака наличия.

Начальное состояние применяется в своей исходной эпохе. После продвижения
программы неизвестные физические величины не рассчитываются по одному
только истёкшему времени. Телеметрия из будущего не используется.

<!-- example: runnable antenna_training_missing_flags -->
```python
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.plugins.training.graph_transformer.model.graph import STATE_FEATURES, prefix_state

intent = demo_intent(scan_count=1)
vector = prefix_state(intent, [])
def feature(name):
    position = 2 * STATE_FEATURES.index(name)
    return vector[position:position + 2]

assert feature('elapsed_s') == [0., 1.]
assert feature('available_resource_fraction') == [1., 1.]
assert feature('battery_charge_ah') == [0., 0.]
assert feature('elevation_margin_deg') == [0., 0.]
```

Физические ограничения движения, временные окна и геометрия остаются
в [антенном L3](../../L3_simulator/antenna/simulator.md). Создание учебных эпизодов
и происхождение меток описаны в [подготовке данных](../DATA.md).
Исходник преобразований — [features.py](../../../src/mission_planner/plugins/training/graph_transformer/environment/antenna/features.py).

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
