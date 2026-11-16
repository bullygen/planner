# Наземные станции в сеансе космической РСДБ

Космическая база образуется только тогда, когда наблюдение аппарата
совместимо с участием наземной станции. Недостаточно указать её координаты:
нужны рабочий диапазон, доступное время и, для расчёта шума, чувствительность.
Эта глава описывает контракт наземного массива в сценарии КРСДБ.
Модель движения наземной антенны является отдельным модулем.

## Состав каталога

В `scenario.config` задаются `array_id` и непустой список `stations`.
Каждая станция описывается следующими величинами:

| Поле | Значение |
| --- | --- |
| `station_id` | Непустое уникальное имя станции в массиве |
| `ecef_m` | Три земные геоцентрические координаты, метры; нулевой вектор недопустим |
| `bands` | Явный непустой список диапазонов без повторений |
| `sefd_jy` | Положительный конечный SEFD по используемым диапазонам, Ян |
| `availability` | Разрешённые интервалы `[start_s, end_s)` относительно эпохи сценария |
| `unavailable` | Интервалы общей недоступности станции |
| `observation_unavailable` | Интервалы отсутствия наблюдений |
| `available`, `enabled` | Логические признаки общей доступности и включения |
| `min_elevation_deg` | Минимальная геометрическая высота источника, градусы |
| `provenance` | Происхождение координат, диапазонов, чувствительности и доступности |

Список диапазонов и словарь чувствительностей отвечают на разные вопросы.
Лишний ключ в `sefd_jy` не включает отсутствующий диапазон в `bands`.
Наличие измерений SEFD также не подтверждает доступность станции во времени.

## `validate_ground_array(scenario, *, require_sensitivity=True)`

Функция проверяет структуру массива до расчёта геометрии и выделения
научных массивов. Она возвращает список станций, а не исправленный каталог.
Идентификаторы должны быть уникальными, интервалы — конечными и
положительной длины, логические признаки — именно `bool`.

При `require_sensitivity=True` для каждого объявленного диапазона требуется
положительный SEFD. При `False` чисто геометрический расчёт может обходиться
без этого поля. Если SEFD всё же передан, его корректность проверяется
и в геометрическом режиме.

Вне учебного режима нужны `provenance.synthetic=False` и непустые ссылки
`coordinates`, `availability`, `bands`; при расчёте чувствительности —
также `sefd`. Проверка наличия ссылок не устанавливает истинность измерений.
Ошибки структуры дают `SVLBI_GROUND_ARRAY_INVALID`, неполное происхождение
рабочих данных — `SVLBI_GROUND_EVIDENCE_REQUIRED`.

<!-- example: runnable validate_space_ground_array -->
```python
import erfa
from astropy.time import Time
from mission_planner.domain import EngineProfile, ScenarioSnapshot
from mission_planner.plugins.science.astrometry.ground_array import validate_ground_array

epoch = Time(51544.5, format='mjd', scale='utc').isot + 'Z'
station = {
    'station_id': 'example-station',
    'ecef_m': erfa.gd2gc(1, 0.0, 0.0, 0.0).tolist(),
    'bands': ['GP3'], 'sefd_jy': {'GP3': 2000.0},
    'availability': [[0.0, 20.0]], 'min_elevation_deg': 10.0,
    'available': True, 'enabled': True, 'provenance': {'synthetic': True},
}
scenario = ScenarioSnapshot(
    name='ground-catalogue', scenario='svlbi', epoch_utc=epoch,
    horizon_s=20.0, time_quantum_s=1.0, frame='GCRS',
    profile=EngineProfile(name='models', twin='soap'),
    config={'array_id': 'example-array', 'stations': [station]},
)
stations = validate_ground_array(scenario)
assert stations[0]['station_id'] == 'example-station'
```

Здесь создан вход для проверки каталога. Он не является полной задачей
динамики аппарата: орбита, аппаратура и остальные входы сеанса задаются
отдельно. Числа станции в примере не являются измеренной геодезической
конфигурацией.

## `station_available(station, begin, end)`

Функция отвечает, доступен ли **весь** интервал наблюдения. Начало и конец
задаются в секундах от эпохи сценария. Объединяются разрешённые интервалы,
после чего проверяется включение

$$
[t_0,t_1)\subseteq\bigcup_k [a_k,b_k).
$$

Дополнительно интервал не должен пересекать запреты общей доступности
и наблюдений. Оба логических признака должны разрешать участие.
Пустой список `availability` означает отсутствие времени наблюдений.

<!-- example: runnable station_availability -->
```python
from mission_planner.plugins.science.astrometry.ground_array import station_available

station = {
    'availability': [[0.0, 10.0], [10.0, 20.0]],
    'available': True, 'enabled': True,
    'unavailable': [], 'observation_unavailable': [],
}
assert station_available(station, 5.0, 15.0)
station['observation_unavailable'] = [[12.0, 13.0]]
assert not station_available(station, 5.0, 15.0)
assert station_available(station, 0.0, 10.0)
```

Функция используется после проверки каталога. Она не проверяет высоту
источника и не рассчитывает движение привода — для этого нужны
[геометрия](../../physics/astrometry/coordinates.md) и
[модель антенны](../../physics/antenna/motion.md).

## `supports_band(station, band, *, require_sensitivity=True)`

После проверки каталога метод возвращает логический результат:
диапазон должен присутствовать в `bands`, а при расчёте чувствительности —
также в `sefd_jy`. Он не угадывает диапазон по частоте соседнего приёмника
и не переносит SEFD между диапазонами.

<!-- example: runnable station_band_selection -->
```python
from mission_planner.plugins.science.astrometry.ground_array import supports_band

station = {'bands': ['GP3'], 'sefd_jy': {'GP3': 2000.0, 'GP4': 3000.0}}
assert supports_band(station, 'GP3')
assert not supports_band(station, 'GP4')
assert supports_band({'bands': ['GP3']}, 'GP3', require_sensitivity=False)
```

## Как это связано с калибровкой и научным измерением

Требуемые станции калибровки перечисляются через `required_station_ids`.
Для научного скана и связанной калибровки проверяются соответствующие
интервалы доступности и видимость. Если станция не участвовала в пригодной
калибровке, её данные нельзя автоматически считать калиброванными только
по наличию научного скана в расписании.

Для полного расчёта задержек ARIADNA нужны дополнительные станционные
сведения, задаваемые её конфигурацией: скорости, опорная эпоха координат,
тип монтировки и осевой сдвиг. Базовый список `stations` не заменяет
этот научный вход. Для шума базы используются SEFD двух приёмников и
[радиометрическая формула](../../physics/instrumentation/receivers.md).

[Определения функций](../../../src/mission_planner/plugins/science/astrometry/ground_array.py)
· [Космическая РСДБ: измерения](../../L4_science/spacecraft/interferometry.md).
