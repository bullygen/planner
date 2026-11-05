# Научные наблюдения и оценка КРСДБ

[Раздел КРСДБ](README.md) · [Источники](../../reference/SOURCE_BOUNDARIES.md)

Документ сопоставляет КРСДБ §§15/21 и КА §28 с L4. Код находится в
`plugins/science/svlbi.py`, `svlbi_geometry.py`, `svlbi_records.py`,
`svlbi_image_metrics.py` и `spacecraft/spacecraft_mission.py`; геометрия/единицы — в `physics`. Добавление научной
модели другого прибора не требует изменений общих MSB операций.

## Путь данных

Профиль КРСДБ выбирает пару движков согласно задаче:

| Уровень | `profile.observation` | `profile.science` | Выход |
| --- | --- | --- | --- |
| `geometry_only` | `uv_geometry` | `uv_beam` | Проекции баз и геометрическая диаграмма |
| `visibility_and_image` | `visibility` | `image` | Синтетические visibility, шум и восстановление |

Оба научных режима используют полный внешний Python API
[ARIADNA](../../development/upstream/ariadna/README.md). Нужны явная
`science.delay_model` и покрывающая опорные узлы телеметрия L3.
Стандартный пример планирования не включает L4 и не требует этих файлов.

Публичные операции обоих режимов работают с сохранённым исполнением:

```python
dataset = planner.synthesize(execution, seed=42)
evaluation = planner.infer(dataset)
```

`execution` — TwinRunResult с фактически исполненными действиями и
position/velocity телеметрией. L4 использует только подходящие `science_scan`
источника `science.sky_model.source_id` (полный режим) или
`science.geometry.source_id` (геометрический), учитывает сервис, калибровку,
совместимость приёмников/станций и маски потерянных данных. Неисполненный скан
не создаёт visibility. Ошибка части прогноза не удаляет уже пригодные данные.

На каждом пригодном интервале вычисляется база КА–станция и её `(u,v,w)`
проекция в длинах волн. Орбита интерполируется по положениям и скоростям L3;
выход за покрытую телеметрией область запрещён. В режиме `visibility_and_image` интервалы делятся по заданному
coherence time. Gauss–Legendre квадратура усредняет Fourier measurement
equation с w-term по времени и полосе. Изображение задаёт интегральные Jy
на пиксель, частотное изменение — явный скаляр или карта spectral index.
Эволюция изображения со временем, GRMHD и оценивание параметров тени не
реализованы.

В составной программе КА `MissionObservationEngine` передаёт сеансу его
сохранённый профиль, временную ось и фактическую миссионную телеметрию.
`MissionScienceEngine` сохраняет результат каждого сеанса отдельно и
публикует метрики как `svlbi:<session_id>:<metric>`. Single Dish остаётся
отдельной моделью; её completion не превращается в точность изображения.

## Чувствительность и восстановление

Для одной поляризации и базы:

\[
\sigma = \frac{\sqrt{\mathrm{SEFD}_a\mathrm{SEFD}_b}}
                 {\eta\sqrt{2 B\tau}}.
\]

SEFD и σ выражены в Jy, B — в Hz, τ — в s. Источник —
[NRAO Baseline Sensitivity](https://science.nrao.edu/facilities/vlba/docs/manuals/oss2022B/bsln-sens).
τ не превышает заданный coherence time. Закон улучшения как √(Bτ) относится
к этой модели с неизменными остальными параметрами; весь длинный скан нельзя
объявлять когерентным. При фиксированном числе сканов увеличение длительности
может добавить coherence-интервалы: их количество не обязано уменьшаться.

К thermal covariance добавляется явно заданная post-calibration covariance
в Jy²; production требует её наличия. Sandbox допускает идеальную калибровку.
Шум генерируется по сохранённому seed. GLS учитывает полную covariance через
Cholesky whitening. Восстановление решает ограниченную least-squares задачу
с неотрицательными пикселями и явным `ridge_precision_jy_minus2` через
[SciPy lsq_linear](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.lsq_linear.html).
Ранг данных, наличие prior и сходимость публикуются раздельно; регуляризация
не делает измерительную задачу идентифицируемой.

Dense бюджеты `max_visibilities`, `max_operator_elements`,
`max_covariance_elements` проверяются до добавления очередного измерения.
Предел пикселей задаётся `sky_model.max_dense_pixels`. Это ограничения данного
вычислителя, а не доказательство пригодности dense GLS для полного сеанса.
Лимит памяти процесса задаётся отдельно в настройках вычислительных ресурсов.

## Метрики изображения

Численная `metrics.image_fidelity` отличается от строкового поля
`ScienceEvaluation.fidelity`, которое обозначает уровень модели.
По уравнению (1) [Andrianov et al.](https://arxiv.org/html/2006.10120v2):

\[
F=\frac{\max_i M_i}{\sqrt{N^{-1}\sum_i(I_i-M_i)^2}}.
\]

Здесь M — эталон, I — восстановление на той же сетке и в той же шкале потока.
Реализация не подгоняет поток и не сдвигает изображения. Это исходная формула
F; отдельное нормированное сравнение статьи не объявляется воспроизведённым.
При точном совпадении математически F=+∞: JSON содержит `null`, а
`inference.image_fidelity_definition.status=exact_match_infinite`.
Конечный обратный показатель `image_peak_normalized_rmse=RMS/max(M)` тогда
равен нулю. Он удобен для min-цели L1 без произвольного ограничения F сверху.

| Метрика | Смысл и направление |
| --- | --- |
| `image_fidelity` | Peak эталона / RMS ошибки; больше лучше, точное совпадение имеет отдельный статус |
| `image_peak_normalized_rmse` | RMS ошибки / peak эталона; меньше лучше, безразмерная обратная F |
| `image_nrmse` | Евклидова относительная ошибка `norm(I−M)/norm(M)`; меньше лучше |
| `image_ssim` | SSIM по изображению, data range эталона, окно до 7 пикселей; при нулевом диапазоне `null` |
| `image_normalized_correlation` | Косинус между векторами пикселей; отдельно от F, нечувствителен к общему положительному множителю |
| `weighted_residual_chi2` | Квадрат нормы whitened невязки данных; не метрика сходства с эталоном |
| `fisher_rank`, `identifiable` | Ранг измерительной системы и полнота ранга, без prior |
| `reconstruction_converged` | Статус численного solver; не подтверждение правильности sky model |

NRMSE/SSIM вычисляются библиотекой
[scikit-image](https://scikit-image.org/docs/stable/api/skimage.metrics.html).
Их значения не складываются в самодельный общий score. Например, отдельная
цель задаётся в `scenario.config.objectives` через Python или редактор GUI:

```json
{"name": "image_error", "source": "science", "metric": "image_peak_normalized_rmse", "direction": "min", "unit": "1"}
```

Для составной миссии имя метрики включает namespace конкретного сеанса.
Неизмеренные научные компоненты не заменяются нулём, priority или числом сканов.

## Полнота требований научной ценности

| Пункт §15 | Реализовано | Остаток реализации |
| --- | --- | --- |
| 15.1: cell occupancy, radial/angular coverage, largest hole, polar-angle gap, короткие/длинные проекции, overlap | Сохранены численные uv samples и их график | Нет полного набора этих количественных метрик. Генератор использует space–ground базы; ground–ground samples и overlap не вычисляются |
| 15.2: beam, разрешение, FWHM, sidelobes, eccentricity | Есть диагностические dirty image/beam для диагональных весов и независимый geometry-only beam с равными весами samples | Нет FWHM, peak/integrated sidelobe и eccentricity. Оценка λ/D не заменяет форму beam и не даёт этих величин автоматически |
| 15.3: sensitivity и scan length | Radiometer noise, coherence-разбиение, время/полоса, отдельный расход ресурсов | Нет завершённого численного сравнения длительностей всей сессии; коррелированные/смазанные samples нельзя считать независимыми по одному их количеству |
| 15.4: fast score и финальное изображение | Synthetic visibilities → positive GLS → F, SSIM, NRMSE, отдельные L1 objectives | Формула `Q_fast=f(...)` не определена постановкой и не подменена эвристикой. Ошибки ring/shadow параметров требуют соответствующей научной модели |

Следовательно, §15 остаётся частичным после добавления F.

## Формат observations и уровни L4

`SyntheticDataset.records` использует контракт `svlbi-observation-1.0`.
JSON Schema поставляется в `plugins/science/schemas/svlbi-observation-1.0.json`;
`validate_observation_record` проверяет схему, конечность чисел и время.

| Поля записи | Смысл и единицы |
| --- | --- |
| `schema_version`, `level` | Версия контракта и один из двух уровней L4 |
| `scan_id`, `target_id`, `ground_station_id`, `band`, `usable` | Идентификаторы действия, цели, станции, диапазона; сохраняются только пригодные интервалы (`usable=true`) |
| `time_utc`, `time_s`, `start_s`, `end_s` | Середина интервала в UTC и относительных SI-секундах; начало/конец относительно эпохи сценария. Преобразование учитывает високосные секунды |
| `spacecraft_state` | Положение `position_m` и скорость `velocity_m_s` в GCRF из Hermite-интерполяции L3; `scope=translational`. Угловое состояние не достраивается, полный TwinRunResult остаётся исходным свидетельством |
| `u_lambda`, `v_lambda`, `w_lambda` | Проекция базы в длинах волн выбранной частоты |
| `frequency_hz` | Частота в Hz |
| `visibility_real`, `visibility_imag` | Реальная и мнимая части visibility в Jy; `null` в геометрическом режиме |
| `sigma_visibility` | Thermal σ одной квадратуры в Jy (`sigma_visibility_scope=thermal_per_quadrature`); `null` в геометрическом режиме |
| `service_goal_id`, `calibration_goal_id`, `calibration_status` | Связь с фактически исполненным обслуживанием и калибровкой на той же станции |

Единицы повторены в `provenance.record_units`. Добавленная калибровочная
неопределённость полного режима хранится в полной covariance отдельно от
thermal σ. Порядок её координат: все real, затем все imag; это явно записано
в `provenance.complex_covariance_order`. Численный `arrays.uvw_lambda`
соответствует тем же строкам; квадратура полного режима находится в `arrays`.

## Геометрический режим

Он требует исполнение L3, координаты цели/станций, диапазоны и частоты,
доступность станций, сервис/калибровку и явную настройку выборки. Sky image,
SEFD, coherence time, bandwidth, covariance и solver не требуются. Проверки
чувствительности L2 и полного L4 остаются обязательными в их режимах.
Геометрия подтверждает исполнение и видимость калибровки, но не её поток,
SNR или точность коррекции gain; эта граница сохранена в provenance.

Пример **настройки**, не оптимальная сетка для любого источника:

```json
{
  "source_id": "M87",
  "sample_interval_s": 5.0,
  "max_samples": 10000,
  "beam_weighting": "equal_samples",
  "beam_grid": {
    "shape": [65, 65],
    "pixel_direction_cosine": 1e-11,
    "max_pixels": 4225
  }
}
```

Поместите объект в `scenario.config.science.geometry`, задайте частоты в
`science.bands.<band>.frequency_hz` и выберите пару `uv_geometry`/`uv_beam`.
В GUI эти поля доступны в редакторе конфигурации/профиля. Для сохранённого
TwinRunResult используйте общие операции синтеза данных и научной оценки.
В результате доступны графики пространственных частот и диаграммы.
[Python-пример](../../../tutorials/38_svlbi_geometry.py) создаёт копию
исполнения с выбранным профилем и вызывает те же `synthesize`/`infer`.

Каждый пригодный интервал делится на равные части не длиннее
`sample_interval_s`; UV вычисляются в серединах. Это монохроматические
samples, без time/bandwidth smearing. Для сетки направляющих косинусов
`l,m` вычисляется отклик точечного источника в центре:

\[
 B(l,m)=\frac1N\sum_{k=1}^{N}\cos\left(2\pi\left[
 u_k l+v_k m+w_k(\sqrt{1-l^2-m^2}-1)\right]\right).
\]

Выражение следует из фазовой части measurement equation с w-term
([NRAO, Principles of Interferometry](https://www.aoc.nrao.edu/events/synthesis/2022/slides/Geometry-2022.pdf))
и суммирования sampling с весами
([NRAO, Dirty images and dirty beams](https://www.cv.nrao.edu/~abridle/deconvol/node3.html)).
Центр нормирован к единице. Сопряжённые базы учтены cosine, не считаются
новыми наблюдениями. Равные веса samples — явно выбранный геометрический
proxy, а не веса по thermal noise и не uniform weighting по UV-ячейкам.
Без модели чувствительности нельзя выводить из него SNR.

`max_samples` проверяется до добавления записи, `max_pixels` — до выделения
сетки. Размеры сетки нечётные, все её точки удовлетворяют `l²+m²<1`.
Суммирование хранит массивы размера O(N+P), не плотную матрицу N×P;
время составляет O(NP). Пределы задаёт пользователь под ресурсы сервера.
Пустые данные дают нулевое число observations, `null` для границ баз и
отсутствующую диаграмму. Геометрический результат помечен `fast_estimate`
для обучения; SNR, Fisher, image fidelity и восстановление не создаются.

## Проверка

`tests/test_svlbi_science.py` проверяет radiometer scaling, заданный спектр,
нулевую базу и полное noiseless DFT-восстановление изображения 3×3.
F проверяется на заранее вычисленном значении 8, удвоенном потоке, точном
совпадении, общей шкале 10⁻²⁰⁰/10²⁰⁰ и ошибочных входах. Тесты sequence/ground
проверяют маски сервиса, калибровки, приёмников и станций на 18 visibility.
Два теста fixed sessions проверяют делегирование L4, изменение реальной
входной телеметрии и исключение неисполненного скана с подставным L3.

Дополнительно `tests/test_svlbi_geometry.py` проверяет независимость от
sky/SEFD/noise/solver, аналитическую cosine-диаграмму 3×3, общие masks,
UTC на високосной секунде, единицы состояния, budgets до allocations и
сохранение через MSB с графиками. Проверка GUI скрывает изображение для
геометрического режима.

Свидетельство — `build/certification/svlbi-geometry/final.json`:
131 короткая проверка из установленного wheel, без настоящего SOAP,
миссионного расчёта, обучения и живых каталогов. Это подтверждает программные
границы и аналитические примеры, но не воспроизведение imaging-экспериментов
статьи, пригодность реальных входов или научное преимущество расписания.
