# L4 — измерения и оценивание

Научный расчёт разделён на формирование измерений и оценивание параметров.
Первая часть получает исполнение L3 и возвращает `SyntheticDataset`.
Вторая получает данные и возвращает `ScienceEvaluation` с показателями и единицами.

Научный профиль выбирается явно. Критерии полезного времени или запаса энергии
можно оценивать без L4. Полнота наблюдений, точность оценивания и качество
изображения — разные показатели; один не заменяет другой.

Для проверки сквозных запусков до разработки научного содержания есть
[номинальный L4 и интерфейс ARIADNA без физических вычислений](WORKFLOW.md).
Он поддерживает сохранение и повторные серии, явно отмечая заглушку.

- [Параметры вращения Земли](astrometry/eop.md).
- [Космическая РСДБ и изображение](spacecraft/interferometry.md).
- [Радиометрия одиночного телескопа](spacecraft/radiometry.md).
- [Солнечные события](spacecraft/solar.md).
- [Доставка и возраст данных](data_transport/delivery.md).
- [Внешний генератор и обработчик: спектр источника через SciPy](external.md).

Несколько научных каналов могут обрабатывать одно сохранённое исполнение
через `AnalyzeExecutionChannels`.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [app.science](../../src/mission_planner/app/science.py) | `science_contract`, `run_science` |
| [domain.science](../../src/mission_planner/domain/science.py) | `checked_observations`, `checked_inference`, `science_identity` |
| [plugins.science_channels](../../src/mission_planner/plugins/science_channels.py) | `validate_channels`, `channel_engines`, `read_channel_result`, `AnalyzeExecutionChannels`, `ScienceChannelsView` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
