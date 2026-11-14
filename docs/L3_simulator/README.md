# L3 — расчёт физического исполнения

Двойник получает расписание и рассчитывает исполнение действий.
`TwinRunResult` хранит выполненные действия, телеметрию, конечное состояние
и нарушения, которые могут потребовать перепланирования.

Динамика аппарата рассчитывается через SoapAdapter. Балансы энергии, памяти,
тепла и топлива учитываются в модулях аппарата. Наземная сеть использует
собственную модель привода и доступности; ресурсная модель аппарата ей не нужна.

[Аппарат и SOAP](spacecraft/simulator.md) · [Антенна](antenna/simulator.md).
[Подключение нового симулятора MuJoCo](external.md) показывает
самостоятельную внешнюю библиотеку и связь её прогнозов с L2.

Происхождение записанных, потерянных и доставленных данных описано отдельно:
[накопители и время поступления](spacecraft/storage.md).

## Надёжность исполнения без научной обработки

Для вопроса «сохранится ли программа при отказах и неопределённости параметров?»
научный генератор необязателен. `assess_ensemble(schedule, registry, configuration)`
из `plugins.twin.uncertainty` исполняет объявленные реализации через L3.
При пустых `profile.observation` и `profile.science` метод `exposure_actions(schedule)`
выбранного двойника задаёт ID действий наблюдения. Антенный двойник выбирает
сканы, SOAP — цели с явным `produces_observations`. Служебные интервалы
не входят в сумму. Длительность считается один раз на действие, а не на станцию.

<!-- example: runnable execution_ensemble_without_science -->
```python
from mission_planner.app.registry import default_registry
from mission_planner.plugins.twin.uncertainty import assess_ensemble
from mission_planner.scenarios.antenna.antennaarray import demo_intent

intent = demo_intent(scan_count=1)
registry = default_registry()
plan = registry.resolve('scheduler', intent.scenario).plan(intent)
report = assess_ensemble(plan, registry, {'seed': 42, 'samples_per_stratum': 1})
assert report['science_enabled'] is False
assert report['samples'][0]['science'] is None
print(report['success_probability'], report['planned_exposure_s'])
```

В этом примере повторяется номинальное исполнение; распределение отказов
не задано. Полученная доля успеха не является измеренной надёжностью реальных
антенн. Для исследования нужны свои `fault_strata` с вероятностями либо
`parameters` и `parameter_covariance`. Единицы случайных входов берутся только
из выбранных L3/L4-модулей; выключенный научный модуль не вызывается.

Результат содержит вероятность успешного исполнения, доверительный интервал,
потерю длительности наблюдений и инженерные запасы по доступной телеметрии.
Без L4 поле `science` остаётся `None`, а `exposure_scope` указывает
`L3_observation_execution`: исполнение ещё не подтверждает пригодность данных.
Для `science_requirements` и `science_degradation` необходимо выбрать оба
научных модуля. Иначе `SCIENCE_REQUIRED` или `SCIENCE_PROFILE_INCOMPLETE`
возвращается до первого физического расчёта, в том числе при адаптивном
`assess_fidelity` из `app.fidelity`.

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
