# Работа с проектом

Проект объединяет исходные задачи, версии расписаний и результаты расчётов.
Общий `MissionPlanner` выполняет операции над этими объектами. Браузер и
командная строка обращаются к тем же данным и вычислительной очереди.

Для изменения входа создаётся новая версия конфигурации. После изменения
физических параметров или действий требуется повторная проверка и выбранный
расчёт исполнения. Результаты вычислений создаются соответствующей операцией.

[Командная строка](CLI.md) · [Чтение результатов](RESULTS.md) ·
[Начало работы в Python](../architecture/API.md).

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [operations.workflow](../../src/mission_planner/operations/workflow.py) | `PlannerOperation`, `Configure`, `Freeze`, `Schedule`, `Check`, `Edit`, `Repair`, `Simulate`, `Synthesize`, `Infer` и другие |
| [app.scenario_runner](../../src/mission_planner/app/scenario_runner.py) | `execute_operation`, `run`, `main` |
| [app.job_manager](../../src/mission_planner/app/job_manager.py) | `utc_now`, `JobManager` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
