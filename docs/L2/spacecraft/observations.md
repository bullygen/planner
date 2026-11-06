# Наблюдения, обслуживание и переходы аппарата

Научная цель задаёт направление, длительность и условия работы прибора.
Служебные действия описывают перенаведение, удержание, калибровку, связь
или разгрузку маховиков. Временные и ресурсные условия проверяются совместно.

В КРСДБ перед сканом требуется обслуживание. Полная тройка научных сканов
связана со своей калибровкой. Выбор каталожного калибратора учитывает запрос
на качество, измеренные характеристики каталога, видимость и его контракт.

Проверка перехода использует предшествующие действия и фактическое состояние
аппарата. Угол между источниками сам по себе не является длительностью
перенаведения. Для длинного сеанса `SvlbiWindowScheduler` уточняет окна,
сохраняя предшествующее исполнение.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [scenarios.svlbi](../../../src/mission_planner/scenarios/svlbi.py) | `demo_resources`, `scan_batch`, `stabilization_after_dump`, `catalogue_demo_intent`, `demo_intent` |
| [scenarios.svlbi_calibration](../../../src/mission_planner/scenarios/svlbi_calibration.py) | `receiver_contract`, `catalogue`, `resolved_sources`, `calibration_request`, `calibration_options`, `calibration_violations` |
| [scenarios.svlbi_sequence](../../../src/mission_planner/scenarios/svlbi_sequence.py) | `sequence_actions`, `sequence_violations`, `execution_dependencies` |
| [plugins.scheduler.svlbi_windows](../../../src/mission_planner/plugins/scheduler/svlbi_windows.py) | `session_hierarchy`, `SvlbiWindowScheduler` |
| [plugins.scheduler.spacecraft.spacecraft_callbacks](../../../src/mission_planner/plugins/scheduler/spacecraft/spacecraft_callbacks.py) | `transition_action`, `goal_for_transition`, `SpacecraftCallbacks`, `install_callbacks` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
