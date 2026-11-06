# Как читать результат расчёта

Сначала прочитайте статус плана и нарушения, затем состояние исполнения.
Успешное размещение действий во времени не означает, что аппарат смог их выполнить.
Научные показатели относятся к данным выбранного научного канала.

В `PlanEvaluation` доступны `schedule`, `twin`, `science`, `objectives` и
единицы показателей. Выключенный научный расчёт даёт `science=None`.
В `TwinRunResult` различайте запланированные и фактически выполненные действия.

Записи телеметрии содержат собственные моменты времени и единицы.
Сигналы разных станций, приборов и таблиц нельзя соединять в одну физическую
траекторию без указания, что именно сравнивается.

Для серии опытов используйте сохранённый протокол, сводку и экспорт результатов.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [scenarios.telemetry.telemetry_views](../../src/mission_planner/scenarios/telemetry/telemetry_views.py) | `describe`, `group_metadata`, `include_antenna_history`, `provide_telemetry` |
| [plugins.experiment.experiment_results](../../src/mission_planner/plugins/experiment/experiment_results.py) | `run_key`, `run_record`, `validate_run`, `run_product`, `read_run`, `compare_runs`, `analysis_product`, `read_analysis` |
| [plugins.experiment.experiment_export](../../src/mission_planner/plugins/experiment/experiment_export.py) | `measurement_rows`, `comparison_rows`, `export_saved`, `archive_export` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
