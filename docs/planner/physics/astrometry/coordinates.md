# Время и направление: от каталога источников к антенне

Каталог задаёт небесное направление на источник. Приводу нужны местные азимут и высота. Преобразование учитывает шкалы времени, вращение Земли, движение полюса и видимое направление. При неверных единицах или системе отсчёта план физически неверен.

Эта глава описывает геометрические функции. Научные задержки РСДБ и UVW
в измерительном расчёте формирует полная внешняя ARIADNA; её отдельные
входы описаны [в руководстве библиотеки](../../external_modules/ARIADNA.md).

## Системы и единицы

Геометрический подбор эпохи по орбитальной таблице доступен отдельно от науки:
`planner.run_task(intent, task='search_orbit_windows', source_id=...,
orbit_path=..., search_start_utc=..., search_end_utc=..., max_mean_projection_m=...,
search_step_s=..., max_gap_s=...)`. `source_id` выбирает запись из
`intent.scenario.config['sources']`. При его отсутствии используется источник
`science.sky_model`, если он задан. Без обоих выборов возвращается
`1297_SOURCE_REQUIRED`. Путь орбиты относителен папке `files` проекта.

`CandidateSearchResult` хранит интервалы, эпохи и входы. Длина окна равна горизонту задачи. Фильтр ограничивает среднюю проекцию геоцентрического положения КА на плоскость, перпендикулярную направлению источника. Он работает без L4, SOAP и ARIADNA. Для видностей или качества изображения требуется отдельный расчёт. `materialize_orbit_window` готовит входы варианта. `compare_orbit_windows` оценивает критерии через L2/L3 и подключённый L4.

| Данные | Соглашение |
| --- | --- |
| Каталожные `ra_rad`, `dec_rad` | Радианы; поле `frame='ICRF'` обозначает каталожные направления ICRS |
| `ecef_m` | Три земные геоцентрические координаты станции в метрах |
| GCRS | Геоцентрическая небесная система, используемая в преобразовании направления |
| ITRS | Земная система, связанная с вращающейся Землёй |
| `epoch_utc` | Исходная эпоха в UTC |
| `offset_s` | Интервал в SI-секундах от исходной эпохи |
| `xp_rad`, `yp_rad` | Координаты движения полюса, радианы |
| `dut1_s` | UT1−UTC, секунды |

В приведённых ниже примерах нулевые поправки ориентации Земли заданы явно
для проверки арифметики API. Для научного опыта нужны соответствующие его
эпохе данные, а не автоматическая подстановка нулей.

## `utc_time(value, *, explicit=True)` — чтение эпохи

Функция из `physics.astrometry.time` принимает календарную строку ISO UTC
с суффиксом `Z` или `+00:00` и возвращает скалярный `astropy.time.Time`.
Дробная часть секунды сохраняется. При допустимой календарной записи
поддерживается секунда координации; невозможная запись не превращается
молча в начало следующего дня.

`explicit=False` предназначен для адаптера формата, где принадлежность
к UTC уже объявлена отдельно. Он разрешает строку без суффикса, но не
выполняет угадывание местного часового пояса. Ошибка формата или календаря
даёт `1505_TIME_INVALID`.

<!-- example: runnable utc_input -->
```python
from astropy.time import Time
from planner.physics.astrometry.time import utc_time

# MJD здесь — явно выбранный физический момент примера.
epoch = Time(51544.5, format='mjd', scale='utc').isot + 'Z'
value = utc_time(epoch)
assert value.scale == 'utc'
assert value.isscalar
print(value.isot)
```

## `times(...)` и `times_array(...)` — время отсчётов

<!-- example: signature planner.physics.astrometry.geometry:times,times_array -->
```python
times(epoch_utc, offset_s, dut1_s)
times_array(epoch_utc, offsets_s, dut1_s)
```

Первый вызов возвращает время одного отсчёта, второй — массив времён.
У массива `offsets_s` должна быть одна размерность, все значения должны
быть конечными. Интервалы прибавляются через `TimeDelta` как SI-секунды.
Календарная строка UTC не используется как равномерная числовая ось.

В объект записывается заданное UT1−UTC. После этого доступны представления
`value.utc`, `value.tt` и `value.ut1`. Именно TT и UT1 используются
при вычислении матрицы ориентации Земли. Сетевая загрузка данных IERS
в этом модуле отключена; недостающие научные поправки должны быть
подготовлены вызывающим кодом.

<!-- example: runnable sample_times -->
```python
import numpy as np
from astropy.time import Time
from planner.physics.astrometry.geometry import times, times_array

epoch = Time(51544.5, format='mjd', scale='utc').isot + 'Z'
origin = times(epoch, 0.0, 0.0)
grid = times_array(epoch, [0.0, 30.0, 60.0], 0.0)
np.testing.assert_allclose((grid - origin).to_value('s'), [0.0, 30.0, 60.0], atol=1e-8)
print(grid.tt.jd)
```

Одноточечные результаты повторных вызовов сохраняются для повторного
использования. Если нужно менять свойства возвращённого объекта времени,
сначала сделайте его копию.

## `eop_values(config)` — явные параметры ориентации Земли

Вход должен содержать `config['eop']` с тремя полями. Результат — кортеж
`(xp_rad, yp_rad, dut1_s)` в порядке, используемом функциями геометрии.
Отсутствующие поля не получают значений по умолчанию.

<!-- example: runnable eop_input -->
```python
from planner.physics.astrometry.geometry import eop_values

configuration = {'eop': {'xp_rad': 1e-7, 'yp_rad': -2e-7, 'dut1_s': 0.1}}
assert eop_values(configuration) == (1e-7, -2e-7, 0.1)
```

Это пример формы входа, а не набор поправок для произвольной эпохи.
Потеря обязательного поля даёт `0876_PHYSICAL_INPUT_MISSING`, неконечное
значение — `0875_PHYSICAL_INPUT_INVALID`.

## `unit_direction(ra_rad, dec_rad)` — единичный вектор

Для прямого восхождения α и склонения δ вычисляется

$$
\mathbf s=
(\cos\delta\cos\alpha,\ \cos\delta\sin\alpha,\ \sin\delta).
$$

Результат — массив NumPy длины три. Углы задаются в радианах.
Склонение должно лежать от минус до плюс половины π, прямое восхождение
должно быть конечным. Для математической функции эквивалентные значения
прямого восхождения естественно повторяются по периоду. Для каталога
действует более строгая проверка следующей функции.

<!-- example: runnable catalogue_direction -->
```python
import math
import numpy as np
from planner.physics.astrometry.geometry import unit_direction

direction = unit_direction(math.radians(30.0), math.radians(60.0))
np.testing.assert_allclose(direction, [math.sqrt(3)/4, 1/4, math.sqrt(3)/2])
assert math.isclose(np.linalg.norm(direction), 1.0)
```

## `source_coordinates(source)` — проверка каталожной записи

Функция принимает отображение с `frame`, `ra_rad` и `dec_rad` и возвращает
пару углов. Нужна явная метка `ICRF`, прямое восхождение в диапазоне
от нуля включительно до 2π исключительно и склонение от −π/2 до π/2 включительно. Преобразования градусов
в радианы или угадывания системы координат здесь нет.

<!-- example: runnable source_record -->
```python
import math
from planner.physics.astrometry.geometry import source_coordinates

source = {'frame': 'ICRF', 'ra_rad': math.radians(30.0), 'dec_rad': math.radians(60.0)}
ra, dec = source_coordinates(source)
assert math.isclose(ra, math.pi / 6)
assert math.isclose(dec, math.pi / 3)
```

Неподдерживаемая или отсутствующая система даёт `1262_SOURCE_FRAME_UNSUPPORTED`,
неверные углы — `0234_COORDINATES_INVALID`.

## `earth_matrix(...)` и `earth_matrices(...)` — вращение из GCRS в ITRS

<!-- example: signature planner.physics.astrometry.geometry:earth_matrix,earth_matrices -->
```python
earth_matrix(epoch_utc, offset_s, xp_rad, yp_rad, dut1_s)
earth_matrices(epoch_utc, offsets_s, xp_rad, yp_rad, dut1_s)
```

Функции возвращают квадратную матрицу с тремя строками или массив формы `(n, 3, 3)`.
Их направление преобразования фиксировано:

$$
\mathbf r_{\mathrm{ITRS}}=R(t)\mathbf r_{\mathrm{GCRS}},\qquad
\mathbf r_{\mathrm{GCRS}}=R(t)^T\mathbf r_{\mathrm{ITRS}}.
$$

Вычисление выполняется через `erfa.c2t06a`, использующую модель
IAU 2006/2000A. На вход передаются TT, UT1 и координаты движения полюса.
Это не поворот с постоянной скоростью вокруг одной неизменной оси.
Один и тот же поворот применим к координатам в метрах или километрах:
матрица безразмерна, единицу длины он не меняет.

<!-- example: runnable earth_rotation -->
```python
import numpy as np
from astropy.time import Time
from planner.physics.astrometry.geometry import earth_matrix, earth_matrices

epoch = Time(51544.5, format='mjd', scale='utc').isot + 'Z'
rotation = earth_matrix(epoch, 0.0, 0.0, 0.0, 0.0)
np.testing.assert_allclose(rotation @ rotation.T, np.eye(3), atol=1e-14)

position_gcrs = np.array([7000e3, 0.0, 0.0])
position_itrs = rotation @ position_gcrs
np.testing.assert_allclose(rotation.T @ position_itrs, position_gcrs, atol=1e-8)
assert earth_matrices(epoch, [0.0, 30.0], 0.0, 0.0, 0.0).shape == (2, 3, 3)
```

Одноточечная матрица доступна только для чтения, поскольку используется
повторно. Для изменения её элементов нужна отдельная копия.

## `apparent_direction(...)` — направление в геоцентрической небесной системе

<!-- example: signature planner.physics.astrometry.geometry:apparent_direction -->
```python
apparent_direction(ra_rad, dec_rad, epoch_utc, offset_s, dut1_s)
```

Входное каталожное направление ICRS преобразуется средствами Astropy в
GCRS на время наблюдения. Физически каталожное и видимое геоцентрическое
направления различаются, в частности, из-за аберрации. Поэтому одного
переименования координат или обычного земного поворота недостаточно.

Возвращается трёхкомпонентный вектор направления, доступный только для
чтения. Собственное движение источника, его расстояние и параллакс
не являются аргументами этого API. В небесно-земной геометрии далее
используется композиция

$$
\mathbf s_{\mathrm{ITRS}}(t)=R(t)\mathbf s_{\mathrm{GCRS}}(t).
$$

<!-- example: runnable apparent_source -->
```python
import numpy as np
from astropy.time import Time
from planner.physics.astrometry.geometry import apparent_direction

epoch = Time(51544.5, format='mjd', scale='utc').isot + 'Z'
direction = apparent_direction(0.0, 0.0, epoch, 0.0, 0.0)
assert direction.shape == (3,)
np.testing.assert_allclose(np.linalg.norm(direction), 1.0, atol=1e-12)
```

## `az_el(...)` — местные азимут и высота

<!-- example: signature planner.physics.astrometry.geometry:az_el -->
```python
az_el(source, station, epoch_utc, offset_s, eop)
```

`source` содержит проверяемые каталожные координаты, `station['ecef_m']` —
три конечные координаты станции. Из них средствами ERFA находятся
геодезические долгота λ и широта φ на эллипсоиде WGS84.
Местный базис задаётся векторами

$$
\mathbf e=(-\sin\lambda,\cos\lambda,0),
$$

$$
\mathbf n=(-\sin\varphi\cos\lambda,-\sin\varphi\sin\lambda,\cos\varphi),
$$

$$
\mathbf z=(\cos\varphi\cos\lambda,\cos\varphi\sin\lambda,\sin\varphi).
$$

Для земного вектора направления вычисляются

$$
a=\operatorname{atan2}(\mathbf s\cdot\mathbf e,\mathbf s\cdot\mathbf n),
\qquad e=\arcsin(\mathbf s\cdot\mathbf z).
$$

Возвращается `(az_deg, el_deg)`: азимут от севера к востоку в диапазоне
от 0 до 360 градусов, высота в градусах. Рефракция не добавляется.
Неподходящие координаты станции дают `1317_STATION_COORDINATES_INVALID`.

<!-- example: runnable local_direction -->
```python
import erfa
from astropy.time import Time
from planner.physics.astrometry.geometry import az_el

epoch = Time(51544.5, format='mjd', scale='utc').isot + 'Z'
source = {'frame': 'ICRF', 'ra_rad': 0.0, 'dec_rad': 0.0}
station = {'ecef_m': erfa.gd2gc(1, 0.0, 0.0, 0.0).tolist()}
azimuth, elevation = az_el(source, station, epoch, 0.0, (0.0, 0.0, 0.0))
assert 0.0 <= azimuth < 360.0
assert -90.0 <= elevation <= 90.0
print(azimuth, elevation)
```

Это результат геометрии, а не разрешение наблюдения. Доступность станции,
маска горизонта и движение привода проверяются отдельно.

## `uvw(...)` — геометрическая проекция вектора базы

<!-- example: signature planner.physics.astrometry.geometry:uvw -->
```python
uvw(baseline_m, ra_rad, dec_rad, wavelength_m)
```

Утилита проектирует трёхкомпонентную базу в локальный небесный базис:
u направлено на восток, v — на север, w — вдоль направления источника.
Если **b** выражена в метрах, а длина волны `λ_0` — в метрах,
результат выражен в длинах волн:

$$
(u,v,w)=\frac{1}{\lambda_0}
(\mathbf e_\alpha\cdot\mathbf b,
 \mathbf n_\delta\cdot\mathbf b,
 \mathbf s\cdot\mathbf b).
$$

База должна быть задана в той же декартовой небесной системе, в которой
строится базис по прямому восхождению и склонению. Передача земного
вектора без нужного преобразования даст другую геометрию. Функция
не принимает описание системы координат и не проверяет его за вызывающий код.

<!-- example: runnable geometric_baseline_projection -->
```python
import numpy as np
from planner.physics.astrometry.geometry import uvw

# Для RA=Dec=0 восток направлен вдоль положительной оси y.
projection = uvw([0.0, 1000.0, 0.0], 0.0, 0.0, 0.01)
np.testing.assert_allclose(projection, [100000.0, 0.0, 0.0])
```

Это геометрическая операция над уже заданным вектором. Полную модель
задержек и UVW научного измерительного канала она не заменяет.
Для неё применяются `AriadnaEopProgram` и `AriadnaSpaceProgram` с собственными
эфемеридами, EOP и проверкой временного покрытия.

[Исходник шкал времени](../../../../src/planner/physics/astrometry/time.py),
[Исходник геометрии](../../../../src/planner/physics/astrometry/geometry.py),
[Модель движения антенны](../antenna/motion.md).
