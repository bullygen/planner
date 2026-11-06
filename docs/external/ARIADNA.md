# ARIADNA: задержки наземных и космических баз

Используется полная внешняя `Interferometer_Delay_Model` через модуль `ariadna`.
Общий коннектор `compute_polynomials` подготавливает вызов, проверяет входные
файлы и возвращает сериализуемые полиномы. При отсутствии библиотеки научный
режим сообщает об отсутствии модели.

```python
from mission_planner.plugins.science.astrometry.ariadna import compute_polynomials
result = compute_polynomials(
    cfx_path=cfx_file,
    ephemeris_path=jpl_file,
    eop_path=eop_file,
    orbit_path=spacecraft_orbit_file,
)
```

Пути в примере должны указывать на подготовленные данные. Для наземной сети
космическая орбита не передаётся. Нужны также каталоги, которые проверяет
коннектор вместе с EOP. Значения полиномов используются внутри их интервалов.

`AriadnaEopProgram` подготавливает задержки и производные для оценки ПВЗ.
`AriadnaSpaceProgram` использует положения и скорости аппарата из L3 для
задержек и UVW баз аппарат–Земля. Самодельной замены модели задержек нет.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.science.astrometry.ariadna](../../src/mission_planner/plugins/science/astrometry/ariadna.py) | `runtime_manifest`, `file_identity`, `PolynomialResult`, `compute_polynomials` |
| [plugins.science.astrometry.ariadna_eop](../../src/mission_planner/plugins/science/astrometry/ariadna_eop.py) | `AriadnaEopProgram` |
| [plugins.science.spacecraft.ariadna_orbit](../../src/mission_planner/plugins/science/spacecraft/ariadna_orbit.py) | `AriadnaSpaceProgram` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
