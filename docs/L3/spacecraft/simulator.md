# Аппарат: динамика и ресурсы

`SoapTwin` соединяет исполнение команд SOAP с проверками прибора и ресурсов.
Входы содержат начальную орбиту и ориентацию, параметры аппарата, команды,
ограничения и данные внешних физических моделей.

В ресурсном расчёте учитываются нагрузка на электрическую шину, заряд
аккумулятора, запись и передача данных, температура и топливо. Характеристики
задаются конфигурацией и паспортом параметров. Неизвестная характеристика
не должна трактоваться как нулевой расход или бесконечный запас.

Запись рассчитывается из явных цифровых потоков и их распределения по SSD.
Время доставки продукта определяется исполненной передачей, а не одной
паспортной скоростью канала. Физические входы и история SOAP отделены от его кода.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.twin.spacecraft.soap_twin](../../../src/mission_planner/plugins/twin/spacecraft/soap_twin.py) | `action_sequence`, `telemetry_rows`, `SoapTwin`, `SoapTransitionOracle` |
| [plugins.twin.spacecraft.spacecraft_resources](../../../src/mission_planner/plugins/twin/spacecraft/spacecraft_resources.py) | `FormatterComponentPowerModel`, `recording_rates`, `unique_downlink_rate`, `piecewise_value`, `resource_intervals`, `spacecraft_resource_trace` |
| [plugins.twin.spacecraft.spacecraft_thermal](../../../src/mission_planner/plugins/twin/spacecraft/spacecraft_thermal.py) | `validate_thermal`, `thermal_interval` |
| [plugins.twin.spacecraft.spacecraft_storage](../../../src/mission_planner/plugins/twin/spacecraft/spacecraft_storage.py) | `StorageLineage`, `stream_band` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
