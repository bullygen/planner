# Подключение новых модулей

Общие данные и операции находятся в `domain`, `app`, `operations` и `ports`.
Предметные модели находятся в `physics`, вычислительные реализации — в
`plugins`, сборка опыта — в `scenarios`.

`ApplicationPlugin` объявляет вычислительные модели, примеры, сценарные
маршруты и расширения представлений. `EngineRegistry` выбирает установленную
реализацию по профилю сценария. Предметный модуль не должен добавлять отдельную
копию общей очереди или механизма хранения.

Внутри предметного кода используются области `spacecraft`, `antenna`,
`astrometry`, `instrumentation`, `statistics`, `data_transport` и `telemetry`.
Композиции нескольких областей могут находиться на общем уровне.

Для дополнительных шагов опыта применяется `ScenarioTask`, запускаемый
общей операцией `run_task`. `ScenarioWorkflow` задаёт последовательность
операций и тип входа для команды `mission-planner scenario`.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [app.extensions](../../src/mission_planner/app/extensions.py) | `ApplicationPlugin`, `WebExtension`, `web_descriptors`, `AssessmentMode`, `PlotView`, `ExampleTemplate`, `ScenarioWorkflow`, `TelemetryView`, `telemetry_view`, `assessment_mode` и другие |
| [app.registry](../../src/mission_planner/app/registry.py) | `implementation_manifest`, `engine_spec`, `EngineRegistry`, `default_registry` |
| [ports.tasks](../../src/mission_planner/ports/tasks.py) | `ScenarioTask` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
