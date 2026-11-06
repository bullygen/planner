# Серии вычислительных экспериментов

Протокол опыта задаёт случаи, методы и случайные зерна. Матрица опытов
создаёт отдельные расчёты; их результаты собираются и сравниваются по
описанным в протоколе показателям.

Экспорт использует сохранённые результаты. Таблицы и рисунки не должны
появляться из повторного незаметного расчёта при открытии отчёта.
Сравнение сохраняет сведения о неудачных вариантах и происхождении входов.

[Несколько аппаратов и общие станции](spacecraft/fleet.md).

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.experiment.experiment_execution](../../src/mission_planner/plugins/experiment/experiment_execution.py) | `select_cell`, `family_for`, `RunExperimentCase`, `RunTrainingExperimentCase`, `ExperimentMatrix`, `CollectExperimentRun` |
| [plugins.experiment.experiment_results](../../src/mission_planner/plugins/experiment/experiment_results.py) | `run_key`, `run_record`, `validate_run`, `run_product`, `read_run`, `compare_runs`, `analysis_product`, `read_analysis` |
| [plugins.experiment.experiment_export](../../src/mission_planner/plugins/experiment/experiment_export.py) | `measurement_rows`, `comparison_rows`, `export_saved`, `archive_export` |
| [plugins.experiment.experiment_plotting](../../src/mission_planner/plugins/experiment/experiment_plotting.py) | `plot_saved`, `main` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
