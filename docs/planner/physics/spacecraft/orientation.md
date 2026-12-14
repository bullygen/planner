# Ориентация аппарата: направление телескопа, крен и геометрические ограничения

Направление телескопа задаёт луч. Крен вокруг этой оси меняет положение экрана, солнечных батарей и антенны связи. Для одного источника могут быть допустимы разные углы крена.

Геометрические функции формируют ориентацию и считают угловые запасы.
Они не определяют необходимое время перенаведения, момент маховиков
или расход топлива. Эти последствия выбранной ориентации проверяет L3.

## Соглашение о кватернионе

В Python API используется порядок `[w, x, y, z]`: скалярная компонента первая.
Кватернион задаёт преобразование из осей корпуса в небесные оси входных
векторов. Если Q — соответствующая матрица вращения, то

$$
\mathbf v_{\mathrm{sky}}=Q\mathbf v_{\mathrm{body}},\qquad
\mathbf v_{\mathrm{body}}=Q^T\mathbf v_{\mathrm{sky}}.
$$

Это соглашение следует явно сохранять при обращении к SciPy:
`Rotation.from_quat(q, scalar_first=True)`. Обычный порядок аргументов
другой библиотеки нельзя предполагать по длине массива.

## `normalized(vector)` — единичный вектор

Вход — конечный ненулевой трёхмерный вектор. Результат — массив NumPy

$$
\hat{\mathbf v}=\mathbf v/|\mathbf v|.
$$

Перед вычислением нормы вектор
масштабируется по наибольшей компоненте, чтобы избежать переполнения
при больших исходных числах. Нулевой, нечисловой или неверно размерный
вектор даёт `1622_VECTOR_INVALID`.

<!-- example: runnable normalized_body_vector -->
```python
import numpy as np
from planner.physics.spacecraft.orientation import normalized

np.testing.assert_allclose(normalized([3.0, 4.0, 0.0]), [0.6, 0.8, 0.0])
np.testing.assert_allclose(normalized([1e300, 1e300, 0.0]), [2**-0.5, 2**-0.5, 0.0])
```

## `attitude_for_target(direction, telescope_axis_body, reference_axis_body, roll_rad)`

`direction` задаёт небесное направление источника. Два следующих вектора
задают ось телескопа и опорную ось в корпусе. Они должны быть ненулевыми
и ортогональными. `roll_rad` — конечный угол крена в радианах.
Возвращается список из четырёх компонент кватерниона.

Обозначим единичную ось телескопа через a, опорную ось через b,
направление цели через s, а выбранное небесное опорное направление через
n. Тогда строятся два базиса и матрица

$$
B_{\mathrm{body}}=[a,\ b,\ a\times b],\qquad
B_{\mathrm{sky}}=[s,\ n,\ s\times n],\qquad
Q=B_{\mathrm{sky}}B_{\mathrm{body}}^T.
$$

При нулевом крене n задаётся проекцией небесного севера на плоскость,
перпендикулярную цели. У полюса используется опорная ось x, чтобы
избежать нулевого вектора проекции. Затем n поворачивается вокруг s
на `roll_rad`. Это определяет конкретное соглашение о нулевом крене.

<!-- example: runnable target_attitude -->
```python
import numpy as np
from scipy.spatial.transform import Rotation
from planner.physics.spacecraft.orientation import attitude_for_target

q = attitude_for_target(
    direction=[0.0, 1.0, 0.0],
    telescope_axis_body=[1.0, 0.0, 0.0],
    reference_axis_body=[0.0, 0.0, 1.0],
    roll_rad=0.0,
)
rotation = Rotation.from_quat(q, scalar_first=True)
np.testing.assert_allclose(rotation.apply([1.0, 0.0, 0.0]), [0.0, 1.0, 0.0], atol=1e-14)
```

## `roll_attitudes(...)` — изменить крен, сохранив луч

<!-- example: signature planner.physics.spacecraft.orientation:roll_attitudes -->
```python
roll_attitudes(quaternions_wxyz, telescope_axis_body, delta_rad, body_rate=None)
```

Можно передать один кватернион формы `(4,)` или последовательность `(n, 4)`.
Кватернионы должны быть единичными. Матрица постоянного поворота вокруг
телескопной оси умножается справа:

$$
Q'(t)=Q(t)R_a(\delta).
$$

Вращение вокруг самой телескопной оси оставляет направление телескопа
прежним во всех точках траектории:

$$
R_a a=a,\qquad Q'(t)a=Q(t)a.
$$

Если передан один вектор угловой скорости корпуса,
он переводится в новые корпусные оси:

$$
\omega'_{\mathrm{body}}=R_a(\delta)^{-1}\omega_{\mathrm{body}}.
$$

Результат — пара `(quaternions, rate)`, где `rate=None`, если скорость
не передавалась. Для массива меняющихся скоростей нужен соответствующий
вызов для каждого вектора; аргумент `body_rate` имеет форму `(3,)`.

<!-- example: runnable roll_preserves_telescope_direction -->
```python
import math
import numpy as np
from scipy.spatial.transform import Rotation
from planner.physics.spacecraft.orientation import roll_attitudes

old_q = [1.0, 0.0, 0.0, 0.0]
old_rate = [0.0, 0.01, 0.0]  # рад/с
new_q, new_rate = roll_attitudes(old_q, [1.0, 0.0, 0.0], math.pi / 2, old_rate)
before = Rotation.from_quat(old_q, scalar_first=True)
after = Rotation.from_quat(new_q, scalar_first=True)
np.testing.assert_allclose(after.apply([1, 0, 0]), before.apply([1, 0, 0]), atol=1e-14)
np.testing.assert_allclose(after.apply(new_rate), before.apply(old_rate), atol=1e-14)
```

Сохранение луча не означает сохранения углов экрана, допустимости связи
или динамической стоимости. Их нужно рассчитывать для новой ориентации.
Неверные кватернионы, угол или скорость дают `1068_ROLL_INPUT_INVALID`.

## `validate_orientation_configuration(configuration)`

Функция проверяет описание геометрических ограничений. Обязательны:

| Поле | Смысл |
| --- | --- |
| `telescope_axis_body` | Ненулевая ось телескопа в корпусе |
| `max_anti_body_angle_deg` | Максимальные углы от антинаправлений Sun, Earth и Moon |
| `safety_buffer_deg` | Вычитаемый инженерный угловой запас |
| `shield_face_constraints` | Список ограничений отдельных граней экрана; может быть пустым |

У грани задаются уникальное `name`, небесное тело `body`, ненулевая
`normal_body` и `minimum_incidence_angle_deg`. Угловые параметры должны
лежать от 0 до 180 градусов. Некорректное описание даёт
`0843_ORIENTATION_INPUT_INVALID`.

## `orientation_margins(...)` — запасы до угловых ограничений

<!-- example: signature planner.physics.spacecraft.orientation:orientation_margins -->
```python
orientation_margins(
    quaternion_wxyz, spacecraft_icrf_m, epoch_utc, offset_s,
    configuration, *, dut1_s,
)
```

Положение аппарата задаётся геоцентрическим вектором в метрах в небесных
осях входа. Для Земли единичное направление равно

$$
d_{\mathrm{Earth}}=-r/|r|.
$$

Для Солнца и Луны
вычисляются геометрические векторы на ту же эпоху из встроенных эфемерид
Astropy. Световое время в этом расчёте не учитывается: это проверка
геометрического просвета, а не интерферометрическая модель задержки.

Если t — небесная ось телескопа, а `d_b` — направление на тело, то
возвращаемый запас от антинаправления равен

$$
m_b=\theta_{\max,b}-\arccos(t\cdot(-d_b))-\beta.
$$

Углы результата выражены в градусах; β — `safety_buffer_deg`.
Важно, что задаётся максимальное отклонение от **антинаправления**, а не
минимальный угол до самого тела.

Для нормали грани n применяется другое условие:

$$
m_{\mathrm{face}}=\arccos((Qn)\cdot d_b)-\theta_{\min}-\beta.
$$

Функция возвращает словарь запасов. Отрицательное значение означает
нарушение объявленного углового условия; само по себе оно не является
ошибкой формата входа.

<!-- example: runnable orientation_clearances -->
```python
import math
from astropy.time import Time
from planner.physics.spacecraft.orientation import orientation_margins

epoch = Time(51544.5, format='mjd', scale='utc').isot + 'Z'
configuration = {
    'telescope_axis_body': [1.0, 0.0, 0.0],
    'max_anti_body_angle_deg': {'Sun': 80.0, 'Earth': 80.0, 'Moon': 80.0},
    'safety_buffer_deg': 2.0,
    'shield_face_constraints': [],
}
margins = orientation_margins(
    [1.0, 0.0, 0.0, 0.0], [1e8, 2e8, 0.0], epoch, 0.0,
    configuration, dut1_s=0.0,
)
expected_earth_margin = 80.0 - math.degrees(math.acos(1 / math.sqrt(5))) - 2.0
assert math.isclose(margins['anti_earth_margin_deg'], expected_earth_margin)
print(margins)
```

### `orientation_margins_batch(...)`

Пакетный вариант принимает массивы кватернионов `(n, 4)`, положений `(n, 3)`
и времён `(n,)`. Результат — словарь массивов запасов той же длины.
Каждый отсчёт вычисляется на своей эпохе; функция не заменяет промежуточные
отсчёты интерполяцией между редкими опорными точками.

<!-- example: runnable orientation_clearances_batch -->
```python
import numpy as np
from astropy.time import Time
from planner.physics.spacecraft.orientation import orientation_margins_batch

epoch = Time(51544.5, format='mjd', scale='utc').isot + 'Z'
configuration = {
    'telescope_axis_body': [1.0, 0.0, 0.0],
    'max_anti_body_angle_deg': {'Sun': 80.0, 'Earth': 80.0, 'Moon': 80.0},
    'safety_buffer_deg': 2.0, 'shield_face_constraints': [],
}
result = orientation_margins_batch(
    [[1.0, 0.0, 0.0, 0.0]] * 2,
    [[1e8, 2e8, 0.0]] * 2,
    epoch, [0.0, 10.0], configuration, dut1_s=0.0,
)
assert result['anti_earth_margin_deg'].shape == (2,)
np.testing.assert_allclose(result['anti_earth_margin_deg'][0], result['anti_earth_margin_deg'][1])
```

## Геометрия бортовой антенны связи

`validate_virk_configuration(configuration)` проверяет матрицу крепления `mount_to_body_matrix`, пределы азимута и угла места, минимальную высоту КА на станции, ширину луча и точность ориентации и скорости. Матрица должна задавать собственное ортогональное вращение. Функция возвращает матрицу и предел скорости направления.

`virk_geometry(...)` получает ориентацию, положение аппарата в GCRS,
земные координаты станции, эпоху, время, EOP и конфигурацию установки.
Сначала станция переводится в небесную систему, затем линия визирования
в оси корпуса и установки:

$$
r_{\mathrm{station,GCRS}}=R^T r_{\mathrm{station,ITRS}},\qquad
d=\frac{r_{\mathrm{station,GCRS}}-r_{\mathrm{spacecraft}}}
{|r_{\mathrm{station,GCRS}}-r_{\mathrm{spacecraft}}|},
$$

$$
d_{\mathrm{mount}}=M^T Q^T d.
$$

Здесь M переводит оси установки в корпус. В её осях азимут считается
от x к y, угол места — к z. Проверяются эквивалентные ветви
углов, включая проход через верхнее положение, если механические
пределы такой вариант разрешают.

В результате отдельно представлены `mechanically_visible`,
`radio_visible`, `mount_solutions_deg` и `ground_elevation_deg`.
`dynamic_status='unknown_dynamic_margin'` означает, что геометрический
вызов не подтвердил движение привода. Ширина луча и точность знания
не являются автоматически вычисленным моментом или запасом привода.

<!-- example: runnable spacecraft_radio_geometry -->
```python
import numpy as np
import erfa
from astropy.time import Time
from planner.physics.astrometry.geometry import earth_matrix
from planner.physics.spacecraft.orientation import attitude_for_target, virk_geometry

epoch = Time(51544.5, format='mjd', scale='utc').isot + 'Z'
station = erfa.gd2gc(1, 0.0, 0.0, 0.0)
station_sky = earth_matrix(epoch, 0.0, 0.0, 0.0, 0.0).T @ station
position = 2.0 * station_sky
q = attitude_for_target(-station_sky, [1, 0, 0], [0, 0, 1], 0.0)
configuration = {
    'mount_to_body_matrix': np.eye(3).tolist(),
    'az_limits_deg': [-180.0, 180.0], 'el_limits_deg': [-90.0, 90.0],
    'ground_min_elevation_deg': 10.0, 'beam_deg': 1.0,
    'attitude_knowledge_deg': 0.01, 'rate_knowledge_deg_s': 0.001,
    'max_direction_rate_deg_s': 0.25,
}
result = virk_geometry(q, position, station, epoch, 0.0, (0.0, 0.0, 0.0), configuration)
assert result['mechanically_visible']
assert result['radio_visible']
assert result['dynamic_status'] == 'unknown_dynamic_margin'
```

Это заданное геометрическое положение над станцией, не интегрированная
орбита. `virk_geometry_batch` выполняет тот же расчёт для массивов времён,
положений и кватернионов и возвращает список словарей.

## `direction_rate_lower_bound(before, after, duration_s)`

Для двух направлений и положительного интервала времени вычисляется

$$
\theta=\operatorname{atan2}(|u\times v|,u\cdot v),\qquad
\bar\omega_{\min}=\theta/\Delta t.
$$

Возвращается нижняя граница средней скорости направления в градусах/с.
Направления нормируются функцией. Если уже эта граница превышает предел,
такой интервал не мог быть пройден без превышения. Обратный вывод неверен:
малая средняя скорость не ограничивает краткий пик между отсчётами.

<!-- example: runnable direction_rate_bound -->
```python
import math
from planner.physics.spacecraft.orientation import direction_rate_lower_bound

bound = direction_rate_lower_bound([1.0, 0.0, 0.0], [0.0, 1.0, 0.0], 10.0)
assert math.isclose(bound, 9.0)
```

[Определения геометрических функций](../../../../src/planner/physics/spacecraft/orientation.py),
[Время и координаты](../astrometry/coordinates.md),
[Ресурсы аппарата](resources.md).
