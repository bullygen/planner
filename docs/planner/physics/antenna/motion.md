# Движение оси антенны и геометрия горизонта

Состояние оси включает положение и скорость. При смене источника учтите начальное движение антенны и требуемую скорость слежения при захвате. Модель рассчитывает длительность, промежуточные положения и возможный перелёт за цель.

Рассматривается кинематика жёсткой оси с ограничениями скорости и ускорения.
Упругие колебания, ограничение производной ускорения и динамика сервопривода
этими функциями не моделируются. Проверка горизонта решает другой вопрос:
доступно ли направление для наблюдения с учётом препятствий.

## `axis_motion(...)` — минимальное время между двумя состояниями

<!-- example: signature planner.physics.antenna.antenna_motion:axis_motion -->
```python
axis_motion(
    position_deg, velocity_deg_s, target_deg, target_velocity_deg_s,
    max_speed_deg_s, acceleration_deg_s2,
)
```

| Аргумент | Значение |
| --- | --- |
| `position_deg` | Начальная координата оси, градусы |
| `velocity_deg_s` | Начальная угловая скорость, градусы/с |
| `target_deg` | Конечная координата оси, градусы |
| `target_velocity_deg_s` | Требуемая конечная скорость, градусы/с |
| `max_speed_deg_s` | Положительный предел модуля скорости |
| `acceleration_deg_s2` | Положительный предел модуля ускорения, градусы/с² |

Функция возвращает `AxisMotion`. На каждой фазе ускорение постоянно:

$$
q(t+\Delta t)=q(t)+v(t)\Delta t+\frac{a\Delta t^2}{2},
\qquad v(t+\Delta t)=v(t)+a\Delta t.
$$

Проверяются оба направления разгона со знаком

$$
s=\pm1.
$$

Для треугольного профиля
квадрат вершины скорости в выбранном направлении равен

$$
p^2=sA(q_1-q_0)+\frac{v_0^2+v_1^2}{2}.
$$

Если требуемая вершина превышает предел V, появляется участок движения
с постоянной скоростью. Из допустимых профилей выбирается самый короткий.
Два направления нужны, в частности, чтобы сначала затормозить с перелётом,
а затем вернуться к близкой цели.

Для начальной и конечной нулевых скоростей расстояние и минимальное время
выражаются так:

$$
d=|q_1-q_0|,\qquad
T=\begin{cases}
2\sqrt{d/A}, & d\leq V^2/A,\\
d/V+V/A, & d>V^2/A.
\end{cases}
$$

В первом случае профиль треугольный, во втором есть участок постоянной
скорости.

<!-- example: runnable minimal_axis_motion -->
```python
import math
from planner.physics.antenna.antenna_motion import axis_motion

short = axis_motion(0.0, 0.0, 10.0, 0.0, 5.0, 2.0)
long = axis_motion(0.0, 0.0, 20.0, 0.0, 5.0, 2.0)

assert math.isclose(short.duration_s, 2 * math.sqrt(5))
assert math.isclose(long.duration_s, 6.5)
assert math.isclose(short.state(short.duration_s)['position_deg'], 10.0)
print(short.record())
```

Входы должны быть конечными числами. Начальная и конечная скорости не могут
превышать заданный предел. Реальная начальная скорость не обрезается новым
ограничением: в таком случае возникает `0336_DRIVE_SPEED_EXCEEDED`. Неверные
параметры дают `0333_DRIVE_PARAMETERS_INVALID`, отсутствие допустимого профиля —
`0335_DRIVE_PROFILE_INFEASIBLE`.

## `AxisMotion` — траектория одной оси

Объект хранит начальные `position_deg`, `velocity_deg_s` и последовательность
`phases`. Каждая фаза — пара `(duration_s, acceleration_deg_s2)`.
Пользоваться фабриками движения удобнее, чем составлять фазы вручную:
сам конструктор структуры не выполняет полный подбор допустимой траектории.

### `duration_s`

Это свойство равно сумме длительностей фаз. Оно не включает дополнительное
время наблюдения или ожидания после окончания движения.

### `state(elapsed_s)`

В момент `elapsed_s` метод возвращает положение, скорость, ускорение и пройденный угол. Время должно лежать между началом и концом траектории включительно. Вне интервала возникает `0736_MOTION_TIME_RANGE`. Ускорение может скачком меняться на границе фаз. В конце оно равно нулю даже при ненулевой конечной скорости.

`path_deg` — интеграл модуля скорости:

$$
\ell(t)=\int_0^t |v(\tau)|\,d\tau.
$$

Он отличается от модуля изменения координаты, если ось разворачивалась.
При вычислении путь делится в точке нулевой скорости,
чтобы этот разворот не потерялся.

### `position_bounds()`

Метод возвращает `(minimum_deg, maximum_deg)` по всей траектории.
Проверяются границы фаз и внутренние точки нулевой скорости.
Так находятся и развороты внутри фазы, которые можно пропустить
при проверке только начала и конца или выборке на редкой временной сетке.

### `record()`

Возвращается обычный словарь с начальными положением и скоростью, списком
фаз и общей длительностью. Его можно записать в JSON или использовать
для построения графика без сохранения Python-объекта траектории.

<!-- example: runnable intermediate_axis_state -->
```python
import math
from planner.physics.antenna.antenna_motion import axis_motion

motion = axis_motion(0.0, 0.0, 10.0, 0.0, 5.0, 2.0)
middle = motion.state(motion.duration_s / 2)
assert math.isclose(middle['position_deg'], 5.0)
assert math.isclose(middle['velocity_deg_s'], math.sqrt(20))
lower, upper = motion.position_bounds()
assert math.isclose(lower, 0.0)
assert math.isclose(upper, 10.0)
```

## `braking_motion(...)` — управляемая остановка

<!-- example: signature planner.physics.antenna.antenna_motion:braking_motion -->
```python
braking_motion(position_deg, velocity_deg_s, deceleration_deg_s2)
```

При работоспособном приводе и заданном положительном замедлении A
используются

$$
T_{\mathrm{stop}}=\frac{|v_0|}{A},\qquad
\Delta q=\frac{v_0|v_0|}{2A}.
$$

Возвращается `AxisMotion` с одной тормозящей фазой. Для нулевой скорости
фаз нет. Это модель управляемого торможения. Она не описывает поведение
механизма при потере питания или управления.

<!-- example: runnable controlled_braking -->
```python
import math
from planner.physics.antenna.antenna_motion import braking_motion

motion = braking_motion(0.0, 4.0, 2.0)
final = motion.state(motion.duration_s)
assert math.isclose(motion.duration_s, 2.0)
assert math.isclose(final['position_deg'], 4.0)
assert math.isclose(final['velocity_deg_s'], 0.0, abs_tol=1e-12)
```

## `axis_motion_at_duration(...)` — движение за заданное время

Сигнатура содержит те же шесть аргументов, что `axis_motion`, и седьмой
`duration_s`. Такой вызов нужен, когда две оси должны закончить движение
одновременно: более быстрая ось не обязана всё время двигаться своим
минимальным по времени профилем.

Рассматриваются начальное ускорение `a_0`, движение со скоростью p и
конечное ускорение `a_1`, где

$$
a_0,a_1\in\{-A,+A\}.
$$

Из интегрирования
получается условие перемещения

$$
q_1-q_0=pT-\frac{(p-v_0)^2}{2a_0}
                +\frac{(p-v_1)^2}{2a_1}.
$$

Проверяются все четыре сочетания знаков ускорений, ограничения скорости
и неотрицательность длительностей фаз. Если вариантов несколько,
выбирается вариант с наименьшим пройденным углом. Требование

$$
T\geq T_{\min}
$$

проверяется до подбора; невозможный профиль даёт `0330_DRIVE_DURATION_INFEASIBLE`.

<!-- example: runnable synchronized_axis_motion -->
```python
import math
from planner.physics.antenna.antenna_motion import axis_motion_at_duration

motion = axis_motion_at_duration(0.0, 0.0, 10.0, 0.0, 5.0, 2.0, 6.0)
assert math.isclose(motion.duration_s, 6.0)
final = motion.state(6.0)
assert math.isclose(final['position_deg'], 10.0)
assert math.isclose(final['velocity_deg_s'], 0.0, abs_tol=1e-12)
```

## `require_axis_limits(motion, limits_deg)` — механические пределы

Пара `limits_deg=[lower, upper]` задаёт допустимый диапазон координаты.
Функция сравнивает его с полными экстремумами траектории и возвращает тот же
объект при успехе. Выход пути за пределы вызывает `0334_DRIVE_PATH_LIMIT`.

Пример ниже намеренно показывает опасность проверки только конечной
координаты. Ось стартует со скоростью в сторону цели, проходит дальше неё,
останавливается и возвращается. Конечная точка допустима, но весь путь — нет.

<!-- example: runnable overshoot_limit -->
```python
import math
from planner.errors import PlannerError
from planner.physics.antenna.antenna_motion import axis_motion, require_axis_limits

motion = axis_motion(0.0, 4.0, 1.0, 0.0, 5.0, 2.0)
assert math.isclose(motion.state(motion.duration_s)['position_deg'], 1.0)
assert math.isclose(motion.position_bounds()[1], 4.0)
assert math.isclose(motion.state(motion.duration_s)['path_deg'], 7.0)
try:
    require_axis_limits(motion, [-1.0, 3.0])
except PlannerError as error:
    assert error.code == '0334_DRIVE_PATH_LIMIT'
```

## `drive_state_vector(state)` — состояние двух осей

Вход — словарь полей `az_deg`, `el_deg`, `az_velocity_deg_s`,
`el_velocity_deg_s`. Возвращается список в этом же порядке.
Если скорости отсутствуют, функция подставляет нули. Это условие покоя,
а не оценка неизвестной измеренной скорости; фактические скорости следует
передавать явно.

<!-- example: runnable drive_state -->
```python
from planner.physics.antenna.antenna_motion import drive_state_vector

state = {'az_deg': 30.0, 'el_deg': 45.0,
         'az_velocity_deg_s': 0.1, 'el_velocity_deg_s': -0.02}
assert drive_state_vector(state) == [30.0, 45.0, 0.1, -0.02]
```

## `horizon_mask(station)` — препятствия по азимуту

Станция задаёт минимальную высоту `min_elevation_deg` и необязательную
`horizon_mask_deg`: список пар «азимут, высота препятствия» в градусах.
Маска кусочно-линейная и периодическая. Она начинается азимутом 0,
заканчивается 360 и имеет одинаковые высоты на этих границах.

Между узлами пары «азимут — высота» высота интерполируется линейно:

$$
h(a)=h_i+\frac{a-a_i}{a_{i+1}-a_i}(h_{i+1}-h_i).
$$

Функция возвращает `(minimum, knots, heights)`. Пустая маска означает
только постоянный минимальный угол. Неверная периодичность, порядок узлов
или высоты вне диапазона от −90 до 90 градусов дают `0486_HORIZON_MASK_INVALID`.

## `cap_margin(...)` — запас высоты для области направлений

<!-- example: signature planner.physics.antenna.antenna_horizon:cap_margin -->
```python
cap_margin(az_deg, el_deg, radius_deg, minimum, knots, heights)
```

Первые три аргумента задают центр и угловой радиус сферической области.
Последние три получаются из `horizon_mask`. Функция возвращает нижнюю
оценку просвета над препятствием, в градусах.

Если область не достигает полюса, её азимутальная полуширина удовлетворяет

$$
\sin\Delta a=\frac{\sin r}{\cos e}.
$$

При вычислении тригонометрических функций градусы переводятся в радианы.

На полученной азимутальной дуге берётся наибольшая высота препятствия.
Оценка запаса равна нижней высоте области минус больший из постоянного
предела и препятствия. Область, достигающая полюса, рассматривается по
всем азимутам. На вход подаются уже проверенные конечные геометрические
величины с неотрицательным радиусом.

<!-- example: runnable horizon_clearance -->
```python
import math
from planner.physics.antenna.antenna_horizon import horizon_mask, cap_margin

station = {
    'min_elevation_deg': 10.0,
    'horizon_mask_deg': [[0.0, 10.0], [90.0, 20.0], [180.0, 10.0],
                         [270.0, 10.0], [360.0, 10.0]],
}
minimum, knots, heights = horizon_mask(station)
margin = cap_margin(45.0, 30.0, 0.0, minimum, knots, heights)
assert math.isclose(margin, 15.0)
```

Радиус такой области в проверке наблюдения связан с изменением направления
между отсчётами. Сам по себе редкий набор положительных высот не доказывает
видимость между ними. Консервативная оценка зависит от заданной границы
скорости изменения направления. Рефракция и ошибка карты препятствий
этой геометрической маской не моделируются.

Сборка двухосного движения, слежение за источником и исполнение расписания
описаны в [расчёте наземной антенны](../../L3_simulator/antenna/simulator.md).
Переход от небесных координат к азимуту и высоте описан
[в главе об астрометрии](../astrometry/coordinates.md).

[Исходник кинематики](../../../../src/planner/physics/antenna/antenna_motion.py),
[Исходник маски горизонта](../../../../src/planner/physics/antenna/antenna_horizon.py).
