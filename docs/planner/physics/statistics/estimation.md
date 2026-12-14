# От измерений к параметрам: ковариация, ранг и линейное оценивание

Состав измерений определяется расписанием. Различимость физических параметров зависит от независимой информации в измерениях и ковариации ошибок. Добавление похожих или коррелированных наблюдений может дать мало новой информации.

Общий модуль решает линейную гауссову задачу. Приборный модуль задаёт её
физический смысл: потоки источников, поправки параметров вращения Земли или
другие величины. Общий решатель не выводит эту модель из названия прибора.

## Математическая постановка

Пусть y — вектор из n измерений, x — вектор из p неизвестных параметров,
A — матрица чувствительности. Предполагается

$$
y=Ax+\varepsilon,\qquad
\mathbb E\varepsilon=0,\qquad
\mathbb E(\varepsilon\varepsilon^T)=C.
$$

В линейной модели потоков элементы x могут измеряться в янских. При
линеаризации задержек элементы x могут быть поправками углов и времени.
Единицы столбца `A_j` должны переводить единицы `x_j` в единицы измерений.
Ковариация `C_ij` имеет единицы произведения соответствующих измерений.
Численный модуль не проверяет эти физические единицы автоматически.

При известной положительно определённой ковариации минимизируется

$$
\chi^2(x)=(y-Ax)^T C^{-1}(y-Ax).
$$

Формально при полном ранге ковариация оценки равна

$$
(A^T C^{-1}A)^{-1}.
$$

Реализация не использует обращение нормальной матрицы
как способ решения. Она сначала преобразует уравнения к единичной
ковариации шума, затем использует разложение по сингулярным значениям и
решение задачи наименьших квадратов.

## `linear_gaussian_estimate(...)` — основной вызов

<!-- example: signature planner.physics.statistics.linear_gaussian:linear_gaussian_estimate -->
```python
linear_gaussian_estimate(
    design, measurements, covariance, *, parameter_scales, rank_rtol,
    prior_covariance=None, prior_precision=None, prior_mean=None,
)
```

| Аргумент | Форма и смысл |
| --- | --- |
| `design` | Конечная матрица A формы `(n, p)` |
| `measurements` | Конечный вектор y формы `(n,)` |
| `covariance` | Полная ковариация C формы `(n, n)`; для непустой выборки положительно определённая |
| `parameter_scales` | Положительные характерные масштабы p параметров, в их единицах |
| `rank_rtol` | Относительный порог определения ранга, строго между 0 и 1 |
| `prior_covariance` | Необязательная ковариация явно заданного априорного распределения |
| `prior_precision` | Вместо ковариации можно задать априорную матрицу точности |
| `prior_mean` | Центр явно заданного априорного распределения; по умолчанию нулевой |

Передавать одновременно `prior_covariance` и `prior_precision` нельзя.
Матрицы могут быть вложенными списками или массивами NumPy. Результат —
словарь с обычными числами и списками, пригодный для сохранения.

Для наглядности восстановим постоянную составляющую и линейный рост по
трём измерениям. Уравнение имеет вид

$$
y_i=a+b t_i.
$$

Время в этом примере
измеряется в секундах, сигнал — в условных единицах; ошибка каждого
измерения равна двум единицам сигнала.

<!-- example: runnable linear_fit -->
```python
import numpy as np
from planner.physics.statistics.linear_gaussian import linear_gaussian_estimate

time_s = np.array([0.0, 1.0, 2.0])
design = np.column_stack([np.ones(3), time_s])
measurements = np.array([1.0, 3.0, 5.0])
covariance = np.eye(3) * 4.0

result = linear_gaussian_estimate(
    design, measurements, covariance,
    parameter_scales=[1.0, 1.0], rank_rtol=1e-12,
)
assert result['status'] == 'VALID'
np.testing.assert_allclose(result['estimate'], [1.0, 2.0])
np.testing.assert_allclose(result['covariance'], [[10/3, -2], [-2, 2]])
assert result['data_rank'] == 2
assert result['dof'] == 1
print(result['estimate'])  # a, b
```

Нулевая невязка в таком искусственном примере не обнуляет формальную
ошибку параметров. В этой модели шум известен через переданную ковариацию;
его дисперсия не оценивается заново из трёх почти идеальных чисел.

## Что означает результат

| Поле | Как его читать |
| --- | --- |
| `status` | `VALID`, когда определена оценка всей заявленной системы; иначе `UNKNOWN` |
| `estimate` | Оценки p параметров в их исходных единицах либо `None` |
| `covariance` | Ковариация параметров; при априорном распределении — апостериорная ковариация |
| `data_rank` | Число независимых комбинаций параметров, различимых по данным |
| `posterior_rank` | Ранг после добавления явно заданной априорной информации |
| `data_identifiable` | Достаточно ли только данных для всех параметров |
| `condition_scaled` | Отношение крайних сингулярных значений преобразованной матрицы при полном ранге |
| `residuals` | Измерения минус отклик оценённой модели, в единицах измерений |
| `residuals_whitened` | Невязки после приведения шума к единичной ковариации |
| `chi_square` | Квадрат нормы этих преобразованных невязок |
| `fisher_data`, `fisher_prior` | Информационные матрицы данных и априорного распределения по отдельности |
| `reason` | Причина отсутствия оценки: например, `no_observations` или `rank_deficient` |

При отсутствии априорного распределения `dof=n-rank`. Если `dof>0`, то `reduced_chi_square=chi_square/dof`. При нулевом `dof` приведённая величина равна `None`. После регуляризации обычная формула числа степеней свободы неприменима, оба поля остаются неопределёнными.

### Масштабы параметров и численный ранг

Если один параметр измеряется угловыми величинами порядка миллиардных долей,
а другой — секундами, сравнивать сырые столбцы матрицы неудобно.
Введите диагональную матрицу масштабов и безразмерный вектор:

$$
D=\operatorname{diag}(s_1,\ldots,s_p),\qquad x=Dz.
$$

После разложения ковариации анализируется преобразованная матрица:

$$
C=LL^T,\qquad H=L^{-1}AD.
$$

Сингулярное значение учитывается в ранге, если

$$
\sigma_j>\texttt{rank\_rtol}\,\sigma_{\max}.
$$

Поэтому масштабы должны
отражать содержательную шкалу параметров; изменение масштаба может менять
численное решение о почти вырожденном направлении. Выходные оценки и
ковариации переводятся обратно в исходные единицы.

## Когда данных недостаточно и что меняет априорная информация

Одно измерение суммы двух величин не разделяет их. При недостаточном ранге
решатель оставляет `estimate` и `covariance` равными `None`. Он не выдаёт
один произвольный представитель семейства решений за измеренные параметры.

Явное гауссово априорное распределение с центром μ и матрицей точности
Λ добавляет штраф

$$
(x-\mu)^T\Lambda(x-\mu).
$$

Для невырожденной совместной задачи

$$
F=A^T C^{-1}A,\qquad
\Sigma_{\mathrm{post}}=(F+\Lambda)^{-1}.
$$

Но меньшая апостериорная ошибка не означает, что данные стали содержать
больше независимой информации. `data_rank` остаётся отдельным полем.
Разброс оценки при повторном шуме и фиксированном истинном параметре равен

$$
\Sigma_{\mathrm{sampling}}
=\Sigma_{\mathrm{post}}F\Sigma_{\mathrm{post}}.
$$

Именно эта матрица возвращается в `sampling_covariance`. Её нельзя
автоматически подменять апостериорной ковариацией.

<!-- example: runnable explicit_prior -->
```python
import numpy as np
from planner.physics.statistics.linear_gaussian import linear_gaussian_estimate

arguments = dict(parameter_scales=[1.0, 1.0], rank_rtol=1e-12)
unknown = linear_gaussian_estimate([[1.0, 1.0]], [1.0], [[1.0]], **arguments)
assert unknown['status'] == 'UNKNOWN'
assert unknown['estimate'] is None

regularized = linear_gaussian_estimate(
    [[1.0, 1.0]], [1.0], [[1.0]],
    prior_precision=np.eye(2), prior_mean=[0.0, 0.0], **arguments,
)
assert regularized['data_rank'] == 1
assert regularized['posterior_rank'] == 2
np.testing.assert_allclose(regularized['estimate'], [1/3, 1/3])
assert regularized['dof'] is None
```

Полученные трети — компромисс между измерением суммы и заданным стремлением
обоих параметров к нулю. Они не являются двумя независимыми измерениями.
При полностью пустой выборке этот API возвращает `UNKNOWN` даже при
переданном априорном распределении.

## `whitened_gaussian_estimate(...)` — уже преобразованные уравнения

Сигнатура похожа на основной вызов, но аргумента `covariance` нет:

<!-- example: signature planner.physics.statistics.linear_gaussian:whitened_gaussian_estimate -->
```python
whitened_gaussian_estimate(
    design, measurements, *, parameter_scales, rank_rtol,
    prior_covariance=None, prior_precision=None, prior_mean=None,
    expected_measurements=None,
)
```

Здесь `design` и `measurements` — уже преобразованные матрица и измерения:

$$
\widetilde A=L^{-1}A,\qquad \widetilde y=L^{-1}y.
$$

Передача исходных измерений с произвольным шумом будет означать другую
задачу, потому что функция считает их шум единичным. Масштабы параметров
и априорные данные задаются в тех же единицах параметров, что в основном API.

Необязательный `expected_measurements` — ожидаемое значение преобразованных
измерений. По нему вычисляется `expected_estimate`, позволяющее увидеть
смещение оценки при заданной модели среднего. Это не дополнительная
реализация случайного шума. `resolution_scaled` показывает отклик оценки
на параметры в масштабированных координатах.

<!-- example: runnable whitened_fit -->
```python
import numpy as np
from planner.physics.statistics.linear_gaussian import whitened_gaussian_estimate

# Исходная ошибка каждого измерения была sigma=2: делим A и y на 2.
design = np.array([[1.0, 0.0], [1.0, 1.0], [1.0, 2.0]]) / 2.0
values = np.array([1.0, 3.0, 5.0]) / 2.0
result = whitened_gaussian_estimate(
    design, values, parameter_scales=[1.0, 1.0], rank_rtol=1e-12,
    expected_measurements=values,
)
np.testing.assert_allclose(result['expected_estimate'], [1.0, 2.0])
```

## `gaussian_prior_root(...)` и `root_information(...)`

`gaussian_prior_root(parameters, *, covariance=None, precision=None, mean=None)`
возвращает матрицу W и центр μ, причём

$$
W^T W=\Lambda.
$$

Ковариация априорного распределения должна быть положительно определённой.
Матрица точности может быть полуопределённой: нулевое направление означает
отсутствие априорного ограничения, а не условно «очень большую» дисперсию.

`root_information(factor, *, rank_rtol)` принимает уже подготовленный
информационный множитель H и возвращает тройку
`(rank, condition, covariance)`. При полном ранге
`covariance=(H.T @ H)^(-1)`. При недостаточном ранге ковариация и число
обусловленности возвращаются как `None`. Дополнительных масштабов эта
функция не вводит.

<!-- example: runnable information_factors -->
```python
import numpy as np
from planner.physics.statistics.linear_gaussian import gaussian_prior_root, root_information

precision = np.diag([4.0, 0.0])
root, centre = gaussian_prior_root(2, precision=precision, mean=[1.0, 0.0])
np.testing.assert_allclose(root.T @ root, precision)

rank, condition, covariance = root_information(2.0 * np.eye(2), rank_rtol=1e-12)
assert rank == 2
assert condition == 1.0
np.testing.assert_allclose(covariance, 0.25 * np.eye(2))
```

Неверные размеры и нечисловые входы дают `0392_ESTIMATOR_INPUT_INVALID`, ошибки
априорного распределения — `0394_ESTIMATOR_PRIOR_INVALID`, численный сбой —
`0393_ESTIMATOR_NUMERIC_FAILURE`. Недостаточный ранг, напротив, является
содержательным исходом расчёта и возвращается словарём со статусом `UNKNOWN`.

## `covariance_matrix(...)` — проверка матрицы ошибок

<!-- example: signature planner.physics.statistics.statistics:covariance_matrix -->
```python
covariance_matrix(value, *, size=None, positive_definite=False)
```

Проверяются квадратная непустая форма, конечность чисел, симметрия и
положительная полуопределённость. `size` при необходимости фиксирует
размер. `positive_definite=True` требует положительной определённости,
необходимой для обращения ковариации шума в основном решателе.

Проверка собственных значений выполняется после выделения диагональных
масштабов:

$$
C=D_\sigma R D_\sigma.
$$

Это позволяет проверять корреляцию,
не смешивая выбор единиц с физической допустимостью матрицы. Нулевая
дисперсия требует нулевых ковариаций с этой компонентой. Функция возвращает
массив NumPy и не исправляет физические дисперсии. Ошибка — `0235_COVARIANCE_INVALID`.

## `gaussian_factor()` и `gaussian_sample()` — совместный шум

`gaussian_factor(covariance)` возвращает множитель L, для которого

$$
LL^T=C.
$$

Он строится по собственным значениям корреляционной матрицы
и не обязан быть треугольным. Допускается вырожденная ковариация.

`gaussian_sample(covariance, rng, n=1)` возвращает массив формы `(n, p)`
с нулевым средним. Строки получаются как независимые стандартные нормальные
векторы, умноженные справа на транспонированный множитель:

$$
E=ZL^T,\qquad Z_{ij}\sim\mathcal N(0,1).
$$

`rng` в обычном вызове — генератор NumPy;
среднее, если оно нужно, добавляется пользователем отдельно.

<!-- example: runnable correlated_noise -->
```python
import numpy as np
from planner.physics.statistics.statistics import (
    covariance_matrix, gaussian_factor, gaussian_sample,
)

covariance = covariance_matrix([[4.0, 4.0], [4.0, 4.0]])
factor = gaussian_factor(covariance)
np.testing.assert_allclose(factor @ factor.T, covariance)
samples = gaussian_sample(covariance, np.random.default_rng(42), n=5)
assert samples.shape == (5, 2)
np.testing.assert_allclose(samples[:, 0], samples[:, 1])
```

Две компоненты здесь полностью коррелированы: в каждом опыте они совпадают.
Они не дают двух независимых отсчётов только потому, что занимают два столбца.

## `family_interval(values, confidence)` — среднее по независимым семействам

Вход — одномерный список **средних по независимым семействам**, а не все
повторы одного и того же опыта. При двух и более семействах используется интервал Стьюдента:

$$
\bar q\ \pm\ t_{(1+c)/2,\,m-1}\frac{s_q}{\sqrt m}.
$$

c — `confidence`, `s_q` — выборочное стандартное отклонение семейных
средних с делителем на единицу меньше числа семейств. Результат содержит
`families`, `mean`, `interval`
и, когда интервал вычислен, описание метода. При одном семействе среднее
определено, а интервал равен `None`. Пустой или нечисловой по конечности
набор не создаёт искусственную уверенность в среднем.

<!-- example: runnable independent_family_mean -->
```python
from planner.physics.statistics.statistics import family_interval

summary = family_interval([10.0, 12.0, 11.0, 9.0], confidence=0.95)
assert summary['mean'] == 10.5
assert summary['interval'][0] < 10.5 < summary['interval'][1]
assert family_interval([10.0], confidence=0.95)['interval'] is None
```

Независимость и применимость такого приближения задаются самим
экспериментом. Разные имена файлов или случайные зерна её не доказывают.

## `binomial_interval(successes, total, confidence=.95)`

Функция возвращает точный двусторонний интервал Клоппера–Пирсона для
биномиальной вероятности. Для k успехов в N независимых испытаниях
границы задаются квантилями бета-распределения:

$$
p_{\min}=\mathrm{Beta}^{-1}(\alpha/2;k,N-k+1),\qquad
p_{\max}=\mathrm{Beta}^{-1}(1-\alpha/2;k+1,N-k),
$$

где

$$
\alpha=1-\texttt{confidence}.
$$

При отсутствии успехов нижняя граница равна нулю.
При успехе во всех испытаниях верхняя равна единице. Требуется хотя бы одно
испытание; число успехов должно быть от нуля до числа испытаний.
Доверительный уровень должен лежать строго между нулём и единицей.

<!-- example: runnable binomial_success -->
```python
from planner.physics.statistics.statistics import binomial_interval

lower, upper = binomial_interval(successes=10, total=10, confidence=0.95)
assert 0.0 < lower < 1.0
assert upper == 1.0
print(lower, upper)
```

Десять успешных испытаний не доказывают вероятность успеха, в точности равную
единице. Интервал имеет смысл при заявленной биномиальной постановке;
набор различных физических отказов без обоснованных вероятностей нельзя
автоматически трактовать как такую выборку.

[Исходник линейного оценивания](../../../../src/planner/physics/statistics/linear_gaussian.py),
[Исходник статистических функций](../../../../src/planner/physics/statistics/statistics.py),
[Радиометрический шум](../instrumentation/receivers.md).
