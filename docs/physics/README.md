# Физические величины и модели

В `physics` находятся функции для геометрии, движения, измерений и
статистического оценивания. Они используются расчётными уровнями и не
заменяют управление проектом или расписанием.

- [Время и координаты](astrometry/coordinates.md).
- [Атмосферные и часовые ошибки](astrometry/atmosphere.md).
- [Явные единицы и их преобразование](units.md).
- [Паспорт физических параметров](parameters.md).
- [Ориентация и геометрические ограничения аппарата](spacecraft/orientation.md).
- [Передача рассчитанной траектории между моделями](spacecraft/trajectory.md).
- [Энергия, память, температура и топливо](spacecraft/resources.md).
- [Движение антенны](antenna/motion.md).
- [Приёмники и запись](instrumentation/receivers.md).
- [Доставка записи из частей и копий](data_transport/coverage.md).
- [Оценивание с ковариацией](statistics/estimation.md).

Паспорт параметров хранит физическую величину, единицу и происхождение
значения. Проектное, наследуемое, синтетическое и неизвестное значения имеют
разный смысл при интерпретации результата.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [physics.units](../../src/mission_planner/physics/units.py) | `physical_unit`, `metric_converter`, `convert_value`, `converted_values` |
| [plugins.parameters](../../src/mission_planner/plugins/parameters.py) | `registry_schema`, `ParameterRecord`, `ParameterRegistry`, `registry_product`, `read_registry` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
