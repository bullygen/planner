# Космическая РСДБ: видности и изображение

Для баз аппарат–Земля используются фактические положения и скорости L3,
координаты наземных станций, модель источника, полосы и чувствительности.
Полная ARIADNA рассчитывает задержки и UVW. Орбитальная телеметрия должна
покрывать требуемые интервалы; экстраполяция за покрытие не заменяет данные.

`VisibilityObservationEngine` формирует комплексные видности по выполненным
пригодным сканам выбранного источника. `VisibilityScienceEngine` восстанавливает
изображение из этих данных. В конфигурации задаются модель яркости, шум,
ковариация, параметры восстановления и ограничения размера массивов.

Профили `uv_geometry` и `uv_beam` дают геометрическое покрытие и диаграмму.
Они используют ту же внешнюю модель задержек, но не заявляют чувствительность
или качество восстановленного изображения.

Профили изображения: `observation="visibility"`, `science="image"`.
Вход `science.sky_model` задаёт один выбранный источник научного канала.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.science.svlbi](../../../src/mission_planner/plugins/science/svlbi.py) | `baseline_noise_jy`, `image_grid`, `fourier_operator`, `spectral_factors`, `averaged_operator`, `validate_spectral_configuration`, `observation_geometry`, `VisibilityObservationEngine`, `VisibilityScienceEngine` |
| [plugins.science.svlbi_geometry](../../../src/mission_planner/plugins/science/svlbi_geometry.py) | `geometry_configuration`, `dirty_beam`, `GeometryObservationEngine`, `GeometryScienceEngine` |
| [plugins.science.spacecraft.ariadna_orbit](../../../src/mission_planner/plugins/science/spacecraft/ariadna_orbit.py) | `AriadnaSpaceProgram` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
