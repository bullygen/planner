# Единицы физических величин в Python API

Число без единицы недостаточно для сравнения вариантов расписания. Например,
значение задержки в микросекундах нельзя непосредственно сравнивать с
порогом в секундах, а заряд аккумулятора в ампер-часах — с энергией в джоулях.
В программе единица задаётся явно; имя поля само по себе её не определяет.

Функции этого модуля выполняют преобразование совместимых единиц. Они не
добавляют физическую модель, которая могла бы связать величины разных типов.
Так, для перехода от заряда к энергии нужно напряжение, а для перехода
от частоты к длине волны — соответствующее физическое соотношение.

## `physical_unit(value)` — чтение единицы

`value` — непустая строка в обозначениях Astropy. Дополнительно закреплено
обозначение `'Ah'`, которое читается как ампер-час `'A h'`.
Возвращается объект единицы Astropy с положительным конечным масштабом.
Пустая строка даёт `UNIT_MISSING`, неподдерживаемая запись — `UNIT_INVALID`.

<!-- example: runnable physical_units -->
```python
from mission_planner.physics.units import physical_unit

charge = physical_unit('Ah')
assert charge.is_equivalent(physical_unit('C'))
assert not charge.is_equivalent(physical_unit('J'))
```

Первое сравнение говорит о совместимости единиц заряда. Оно не говорит,
что одно численное значение можно перенести без множителя: один ампер-час
содержит 3600 кулонов.

## `convert_value(value, source_unit, target_unit, *, field)`

Функция переводит один конечный скаляр между совместимыми единицами.
Для линейного преобразования с множителем $k$ применяется

$$
x_{\mathrm{target}}=k x_{\mathrm{source}}.
$$

`field` — имя величины для сообщения об ошибке. Оно не выбирает единицу
и не участвует в формуле. Результат — `float`. Логические значения,
NaN и бесконечности отклоняются с `METRIC_VALUE_INVALID`, а несовместимые
единицы — с `UNIT_INCOMPATIBLE`.

<!-- example: runnable scalar_unit_conversion -->
```python
from mission_planner.physics.units import convert_value

delay_s = convert_value(250.0, 'us', 's', field='delay')
charge_c = convert_value(2.0, 'Ah', 'C', field='battery_charge')
assert abs(delay_s - 0.00025) < 1e-15
assert charge_c == 7200.0
```

Преобразования Astropy, требующие дополнительных физических эквивалентностей,
здесь отключены. Это действует и тогда, когда другой модуль включил их
глобально. Угол не становится безразмерной величиной по скрытому соглашению,
а частота — длиной волны.

<!-- example: runnable incompatible_units -->
```python
from mission_planner.errors import PlannerError
from mission_planner.physics.units import convert_value

for source, target in [('Ah', 'J'), ('rad', '1'), ('Hz', 'm')]:
    try:
        convert_value(1.0, source, target, field='example')
    except PlannerError as error:
        assert error.code == 'UNIT_INCOMPATIBLE'
    else:
        raise AssertionError('Неожиданное преобразование разных физических величин')
```

## `metric_converter(source_unit, target_unit, *, field)`

Когда много отсчётов имеют одинаковые единицы, не нужно разбирать строки
единиц заново для каждого числа. Эта функция возвращает готовое
преобразование одного значения. Каждое переданное ему число всё равно
проверяется на конечность.

<!-- example: runnable reusable_unit_conversion -->
```python
from mission_planner.physics.units import metric_converter

to_seconds = metric_converter('ms', 's', field='exposure')
assert to_seconds(250.0) == 0.25
assert to_seconds(500.0) == 0.5
```

## `converted_values(values, source_unit, target_unit, *, field)`

Возвращается генератор, который преобразует входной поток за один проход.
Он не создаёт дополнительный список всех отсчётов. Это удобно для
сохранённой телеметрии, когда требуется, например, только максимум или сумма.

<!-- example: runnable streamed_unit_conversion -->
```python
from mission_planner.physics.units import converted_values

values = converted_values([100.0, 250.0, 150.0], 'ms', 's', field='delay')
assert max(values) == 0.25

empty = converted_values([], 'ms', 's', field='delay')
assert max(empty, default=None) is None
```

Разбор единиц в генераторе выполняется при первом отсчёте. Пустой поток
не подтверждает правильность единиц и не означает измерение с нулевым
значением. Единицы конфигурации должны быть проверены отдельно до расчёта.

[Определения функций](../../src/mission_planner/physics/units.py)
· [Форматы входов и результатов](../architecture/DATA.md)
· [Статистическое оценивание](statistics/estimation.md).
