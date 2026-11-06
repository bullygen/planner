# L3 — расчёт физического исполнения

Двойник получает расписание и рассчитывает исполнение действий.
`TwinRunResult` хранит выполненные действия, телеметрию, конечное состояние
и нарушения, которые могут потребовать перепланирования.

Динамика аппарата рассчитывается через SoapAdapter. Балансы энергии, памяти,
тепла и топлива учитываются в модулях аппарата. Наземная сеть использует
собственную модель привода и доступности; ресурсная модель аппарата ей не нужна.

[Аппарат и SOAP](spacecraft/simulator.md) · [Антенна](antenna/simulator.md).
[Подключение нового симулятора MuJoCo](mechanics/mujoco.md) показывает
самостоятельную внешнюю библиотеку и связь её прогнозов с L2.

Происхождение записанных, потерянных и доставленных данных описано отдельно:
[накопители и время поступления](spacecraft/storage.md).

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [ports.engines](../../src/mission_planner/ports/engines.py) | `RoutineCompiler`, `SchedulerEngine`, `TwinEngine`, `SyntheticObservationEngine`, `ScienceEvaluator` |
| [plugins.twin.spacecraft.soap_twin](../../src/mission_planner/plugins/twin/spacecraft/soap_twin.py) | `action_sequence`, `telemetry_rows`, `SoapTwin`, `SoapTransitionOracle` |
| [plugins.twin.antenna.antennaarray](../../src/mission_planner/plugins/twin/antenna/antennaarray.py) | `antenna_trace`, `AntennaTwin` |
| [ports.dynamics](../../src/mission_planner/ports/dynamics.py) | `PlanningTwinEngine`, `GdsDynamicsAdapter`, `GdsDynamicsContext` |
| [domain.dynamics](../../src/mission_planner/domain/dynamics.py) | `checked_twin_result` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
