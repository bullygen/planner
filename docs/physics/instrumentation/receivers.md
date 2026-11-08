# Приёмник: полоса, шум измерения, цифровая запись и мощность

При планировании наблюдения приходится отвечать на разные вопросы: может ли
приёмник наблюдать на нужной частоте, с какой ошибкой будет измерен поток,
сколько данных получится и сколько энергии потребуется. В программе эти
вопросы решаются разными функциями. Широкая радиополоса сама по себе не
задаёт ни частоту цифровых отсчётов, ни распределение потоков по памяти,
ни мощность включённой аппаратуры.

В этой главе сначала проверяется радиочастотная конфигурация, затем
рассчитываются шум и цифровой поток. Числа в примерах выбраны для наглядной
арифметики; они не описывают утверждённую аппаратуру.

## Какие величины нельзя смешивать

| Величина | Смысл | Единица в Python API |
| --- | --- | --- |
| `frequency_hz` | Центральная частота наблюдения | Гц |
| `bandwidth_hz` | Полоса, участвующая в измерении | Гц |
| `rf_range_ghz` | Радиочастотные границы приёмника | ГГц |
| `sample_rate_hz` | Частота цифровых отсчётов одного потока | отсчёт/с |
| `integration_s` | Пригодное время накопления | с |
| `sefd_jy` | Эквивалентная плотность потока шума системы | Ян |
| `group_fractions` | Доли потока, направленные в группы памяти | безразмерные |

Полоса и частота отсчётов относятся к разным сторонам прибора. Согласование
преобразования частот и дискретизации требует аппаратного описания;
функция записи не восстанавливает его из имени диапазона.

## `default_receiver_bands()` — исходные радиодиапазоны

Функция не принимает аргументов и возвращает новый словарь. Каждый элемент
содержит `rf_range_ghz` и `max_bandwidth_hz`:

| Группа | Радиочастотные границы | Максимальная полоса |
| --- | --- | --- |
| GP2 | 33–50 ГГц | 4 ГГц |
| GP3 | 84–116 ГГц | 4 ГГц |
| GP4 | 211–275 ГГц | 4 ГГц |
| GP5 | 300–373 ГГц | 4 ГГц |

Это значения фабрики конфигурации. Расчёт читает параметры, сохранённые в
вашей задаче. Изменение возвращённого словаря не меняет следующий вызов фабрики.

<!-- example: runnable receiver_configuration -->
```python
from mission_planner.physics.instrumentation.instrument_bands import default_receiver_bands

receivers = default_receiver_bands()
receivers['GP5']['rf_range_ghz'][0] = 275.0
assert default_receiver_bands()['GP5']['rf_range_ghz'][0] == 300.0
```

## `validate_receiver_bands(receivers)` — проверка описания

Аргумент — непустой словарь с ключами из GP2–GP5. Можно описать только
используемые группы. Для каждой нужны ровно два поля:
`rf_range_ghz=[lower, upper]` и `max_bandwidth_hz`.

Проверяются конечность чисел и условия

$$
0 < \nu_{\min} < \nu_{\max},\qquad
0 < B_{\max} \leq 10^9(\nu_{\max}-\nu_{\min}).
$$

Границы в правой части заданы в ГГц, максимальная полоса — в Гц.
Множитель переводит разность границ в те же единицы. При успехе возвращается
исходный словарь, а не исправленная копия. Некорректное описание вызывает
`PlannerError` с кодом `RECEIVER_CONFIGURATION_INVALID`.

<!-- example: runnable validate_receiver_configuration -->
```python
from mission_planner.physics.instrumentation.instrument_bands import validate_receiver_bands

receivers = {
    'GP3': {'rf_range_ghz': [84.0, 116.0], 'max_bandwidth_hz': 4e9}
}
assert validate_receiver_bands(receivers) is receivers
```

## `validate_frequency(receivers, band, frequency_hz, bandwidth_hz=0.)`

Функция проверяет конкретную настройку. Центральная частота должна быть
положительной, полоса — неотрицательной. В радиодиапазон должна попадать
вся полоса, а не только её центр:

$$
10^9\nu_{\min}\leq \nu-\frac{B}{2}
\leq \nu+\frac{B}{2}\leq10^9\nu_{\max},
\qquad B\leq B_{\max}.
$$

`band` — ключ приёмника, например `'GP3'`. При успехе возвращается `None`.
Нарушение границ даёт `BAND_INVALID`. Нулевая полоса позволяет проверить
одну частоту; она не означает нулевой шум и не заменяет положительную
полосу в радиометрическом расчёте.

<!-- example: runnable validate_receiver_frequency -->
```python
from mission_planner.errors import PlannerError
from mission_planner.physics.instrumentation.instrument_bands import (
    default_receiver_bands, validate_frequency,
)

receivers = default_receiver_bands()
validate_frequency(receivers, 'GP3', 100e9, 4e9)
try:
    # Полоса выходит за верхнюю границу GP3.
    validate_frequency(receivers, 'GP3', 115e9, 4e9)
except PlannerError as error:
    assert error.code == 'BAND_INVALID'
```

## `radiometer_sigma(...)` — ошибка потока одного телескопа

Функция возвращает среднеквадратичную ошибку плотности потока в янских.
Используется радиометрическое уравнение

$$
\sigma_S=\frac{\mathrm{SEFD}}
{\eta\sqrt{n_{\mathrm{pol}} B t}}.
$$

Полоса и время определяют число усредняемых шумовых отсчётов. Удвоение
времени уменьшает ошибку в корень из двух раз. Две поляризации считаются
независимыми, одинаково чувствительными измерениями потока неполяризованного
источника. Такой выигрыш нельзя переносить на зависимые измерения.

```python
radiometer_sigma(
    *, sefd_jy, bandwidth_hz, integration_s, polarizations, efficiency,
    reference_integration_s=None,
)
```

| Аргумент | Физический смысл и допустимое значение |
| --- | --- |
| `sefd_jy` | Положительный конечный SEFD в Ян |
| `bandwidth_hz` | Положительная конечная полоса в Гц |
| `integration_s` | Положительное пригодное время в с |
| `polarizations` | Целое число 1 или 2 |
| `efficiency` | Эффективность от 0 исключительно до 1 включительно |
| `reference_integration_s` | Время независимого опорного измерения либо `None` |

При заданном опорном времени оценивается разность независимых измерений
«источник — опора». Складываются их дисперсии:

$$
\sigma_{\mathrm{on-off}}=
\frac{\mathrm{SEFD}}{\eta\sqrt{n_{\mathrm{pol}} B}}
\sqrt{\frac{1}{t_{\mathrm{on}}}+\frac{1}{t_{\mathrm{off}}}}.
$$

`None` означает измерение с уже известным вычтенным фоном. Это не
автоматически подобранная опорная экспозиция. В научном расчёте нужно
передавать реально пригодное время после учёта исполнения и потерь данных.

<!-- example: runnable radiometer_noise -->
```python
import math
from mission_planner.physics.instrumentation.radiometry import radiometer_sigma

parameters = dict(
    sefd_jy=1000.0, bandwidth_hz=1e6, integration_s=4.0,
    polarizations=1, efficiency=0.5,
)
sigma = radiometer_sigma(**parameters)
sigma_reference = radiometer_sigma(**parameters, reference_integration_s=4.0)
sigma_longer = radiometer_sigma(**(parameters | {'integration_s': 16.0}))

assert math.isclose(sigma, 1.0)
assert math.isclose(sigma_reference, math.sqrt(2.0))
assert math.isclose(sigma_longer, 0.5)
print(sigma, sigma_reference, sigma_longer)  # Ян
```

Функция не оценивает из недостающих входов дрейф усиления, шум источника,
путаницу источников или качество калибровки. Эти составляющие задаются
отдельно в модели измерения и ковариации. Неверные входы дают
`RADIOMETER_INPUT_INVALID`; выход за численный диапазон —
`RADIOMETER_NUMERIC_RANGE`.

## `baseline_noise_jy(...)` — шум интерферометрической базы

Для двух приёмников используется геометрическое среднее их SEFD:

$$
\sigma_V=\frac{\sqrt{\mathrm{SEFD}_a\mathrm{SEFD}_b}}
{\eta\sqrt{2Bt}}.
$$

```python
baseline_noise_jy(sefd_a_jy, sefd_b_jy, bandwidth_hz, integration_s, efficiency)
```

SEFD задаются в Ян, полоса — в Гц, время — в с. Возвращается шум в Ян.
В генераторе видностей это стандартное отклонение действительной и мнимой
шумовых компонент. Дополнительная ковариация калибровки задаётся отдельно.
Числа должны быть положительными и конечными, эффективность — не больше единицы.
Нарушение даёт `SENSITIVITY_INPUT_INVALID`.

<!-- example: runnable baseline_noise -->
```python
import math
from mission_planner.plugins.science.svlbi import baseline_noise_jy

first = baseline_noise_jy(1000.0, 4000.0, 2e9, 10.0, 0.8)
longer = baseline_noise_jy(1000.0, 4000.0, 2e9, 20.0, 0.8)
assert math.isclose(longer / first, 1 / math.sqrt(2))
print(first)  # Ян на компоненту комплексного измерения
```

## `recording_rates(streams, groups, *, parameter_registry=None)`

Эта функция отвечает за объём данных, а не за чувствительность. Для потока
с частотой отсчётов `f_s`, числом бит b, числом потоков N и коэффициентом
представления c скорость полезной записи равна

$$
R=\frac{f_s b N c}{8},\qquad
c=1\ \text{для real},\quad c=2\ \text{для IQ}.
$$

Результат измеряется в байтах в секунду. В текущем радиоформате
`bits_per_sample` должен быть равен двум. Поляризации учитываются в `streams`,
без дополнительного скрытого множителя. Если I и Q уже описаны как два
real-потока, выбор `iq` повторно удвоит объём.

`groups` задаёт число групп памяти. Каждый поток содержит доли
`group_fractions`: неотрицательные числа с суммой один и длиной `groups`.
Для группы g возвращается сумма

$$
R_g=\sum_s f_{sg}R_s.
$$

<!-- example: runnable recording_volume -->
```python
import numpy as np
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import recording_rates

streams = [{
    'sample_rate_hz': 4e9, 'bits_per_sample': 2, 'streams': 2,
    'representation': 'real', 'group_fractions': [0.25, 0.75],
}]
rates = recording_rates(streams, groups=2)
np.testing.assert_allclose(rates, [0.5e9, 1.5e9])
duration_s = 6.0
print(rates * duration_s)  # [3e9, 9e9] байт по двум группам памяти
```

Для кодированного потока `representation='encoded'` вместо частоты отсчётов
требуется `rate_parameter`. Его положительное значение в бит/с читается
из `ParameterRegistry`. Отсутствующий паспорт даёт `RECORDING_RATE_UNKNOWN`.
Накладные расходы транспортного протокола сами собой к полезной записи
не добавляются. Неверные частоты, разрядность и распределение потока
отклоняются, а не исправляются автоматически.

## `FormatterComponentPowerModel(configuration).power(bands)`

Метод возвращает словарь с `power_w`, `status` и `source`. Сначала
используется явно заданная мощность комбинации приёмников. Для предусмотренных
радиогрупп есть исходная таблица комбинаций. Если агрегатной мощности нет,
нужны состав режима и мощности отдельных устройств:

$$
P_{\mathrm{formatter}}=\sum_k N_k P_k.
$$

Ключ комбинации формируется из отсортированных названий через `+`.
Мощность общей комбинации не обязана равняться сумме одиночных режимов:
часть аппаратуры может быть общей. Пустой список групп использует
`idle_power_w`. Отсутствующий состав неизвестного режима даёт
`PHYSICAL_INPUT_MISSING`.

<!-- example: runnable formatter_power -->
```python
from mission_planner.plugins.twin.spacecraft.spacecraft_resources import FormatterComponentPowerModel

# Условная группа нагрузки, не паспорт радиоприёмника.
model = FormatterComponentPowerModel({
    'receiver_groups': ['camera'], 'idle_power_w': 8.0,
    'component_unit_power_w': {'ADC': 5.0, 'processor': 20.0},
    'component_counts_by_mode': {'camera': {'ADC': 2, 'processor': 1}},
})
assert model.power(['camera'])['power_w'] == 30.0
assert model.power([])['power_w'] == 8.0
```

Форматтер — одна составляющая нагрузки аппарата. Фоновая и дополнительная
мощность действия учитываются отдельно. Строка `status` описывает способ
получения числа, а не подтверждение характеристик реального устройства.

## `declared_receiver_groups()` и `cryogenic_groups()`

Первая функция возвращает группы нагрузки из описания форматтера. Вторая
возвращает подмножество, зависящее от криогенной системы. Для нового состава
прибора зависимость задаётся явно, в том числе пустым списком.
Проверяется включение одного множества в другое; тепло или температура
этими функциями не рассчитываются.

<!-- example: runnable cryogenic_configuration -->
```python
from mission_planner.physics.instrumentation.instrument_bands import (
    declared_receiver_groups, cryogenic_groups,
)

formatter = {'receiver_groups': ['camera']}
resources = {'formatter': formatter, 'cryogenic_receiver_groups': []}
assert declared_receiver_groups(formatter) == ('camera',)
assert cryogenic_groups(resources) == ()
```

## Связь с остальным расчётом

Шум поступает в [задачу оценивания](../statistics/estimation.md).
Потоки и мощности поступают в [расчёт аппарата](../../L3_simulator/spacecraft/simulator.md).
Выбор между режимами выполняется [на уровне оптимизации](../../L1_optimizer/spacecraft/interferometry.md).

Определения функций:
[радиодиапазоны](../../../src/mission_planner/physics/instrumentation/instrument_bands.py),
[радиометрия](../../../src/mission_planner/physics/instrumentation/radiometry.py),
[шум видности](../../../src/mission_planner/plugins/science/svlbi.py),
[запись и мощность](../../../src/mission_planner/plugins/twin/spacecraft/spacecraft_resources.py).
