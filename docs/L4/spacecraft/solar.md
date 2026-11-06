# Солнечные измерения и события

Модуль солнечных наблюдений использует выполненные интервалы наблюдения и
заданные характеристики прибора. Модуль событий связывает измерения с
описанными в конфигурации событиями и условиями обнаружения.

Время экспозиции, обнаружение события и доставка результата рассматриваются
раздельно. Для анализа своевременности используются записи получения продуктов
и показатели возраста данных. Входы основного аппарата и отделяемого модуля
задаются как разные объекты исследования.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.science.spacecraft.solar_observation](../../../src/mission_planner/plugins/science/spacecraft/solar_observation.py) | `observer_schema`, `configuration`, `SolarObservationEngine` |
| [plugins.science.spacecraft.solar_events](../../../src/mission_planner/plugins/science/spacecraft/solar_events.py) | `validate_solar_data`, `solar_dataset`, `threshold_detections`, `solar_summary`, `SolarEventScienceEngine` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
