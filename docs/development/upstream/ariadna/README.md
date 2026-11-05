# Python API ARIADNA

[Внешние модули](../README.md) · [Оценка ПВЗ](../../../scenarios/antenna/EOP_ESTIMATION.md)

Научный режим задержек использует полный внешний
[Interferometer_Delay_Model](https://github.com/Zer0-t0lerance/Interferometer_Delay_Model/tree/1eb9cb7688c433254627fb32331122c5ac2b3c6a),
commit `1eb9cb7688c433254627fb32331122c5ac2b3c6a`. Импорт — `ariadna`.
Источник и упаковка закреплены в `optional_repositories` source lock.
Обычная установка планировщика и оптимизация расписания этот модуль не требуют.

## Установка

Из корня checkout в подготовленном Python/build окружении:

```bash
python scripts/dependencies.py sync --with-science
python scripts/dependencies.py ariadna-wheel
python -m pip install --no-index --no-deps --find-links build/wheels asc-ariadna-runtime==0.1.0+1eb9cb7688c4
```

На рабочей машине вычислительные команды выполняются через
`python3 scripts/local_check.py -- .venv/bin/python ...` с действующими
пределами ресурсов. Сборка продолжает готовые объекты в `build/dependencies`.

`external/astrometry/ariadna` — рецепт Linux wheel с исходными Python bindings,
всеми `src/*.cpp`, DEPHEM и SOFA из внешнего репозитория. Рецепт проверяет
чистый закреплённый checkout. Вычислительные исходники библиотеки не меняются.
`build/wheels/ariadna-receipt.json` содержит hash wheel, source commit
и hashes рецепта упаковки. Каталоги этого source snapshot входят в пакет
`ariadna_data`; native API вызывается через обычный `import ariadna`.

## Данные и вызовы

API предоставляет `init_ephemeris(path)` и
`compute_task_polys(cfx, orbit, eop=..., block=..., degree=..., sample=..., tropo=...)`.
Возвращаются станционные полиномы задержки и `u/v/w`, без записи файлов результата.

Требуются CFX, EOP C04 и соседние `VLBI_ocload_40.cat`, `VLBI_atmload4_12.cat`,
`antenna-info.cat`. Космическая станция требует явный локальный SCF.
Входы и их hashes сохраняются в provenance. При отсутствии входа или модуля
научный запрос завершается ошибкой; профиль без L4 продолжает работать.

Для DEPHEM нужен собственный бинарный формат JPL, а не SPK/BSP:
[описание форматов JPL](https://ssd.jpl.nasa.gov/planets/eph_export.html).
Использованный локальный DE440t —
[linux_p1550p2650.440t](https://ssd.jpl.nasa.gov/ftp/eph/planets/Linux/de440t/linux_p1550p2650.440t),
112720608 byte, SHA-256
`ddd474135f5322c11e205a36cdc8c2c80b440554bc1d9f38f9b4649d85970c8b`.
Файл находится в `data/system/science/ariadna/`; он не включён в Git или
обязательные зависимости приложения. EOP выбирается явно и должен покрывать
научную эпоху: bundled snapshot не объявляется актуальным на любую дату.

## Единицы и границы

`DelayBlock.coef` содержит коэффициенты по возрастанию степени в секундах;
аргумент полинома — секунды от начала блока. `mjd` — целый день,
`utc_start/utc_stop` — доли UTC суток. `u/v/w` также выражены в секундах.
Станционная задержка отнесена к геоцентру; базовый observable в адаптере —
разность `station_b − station_a` при общем геоцентрическом времени.
Полиномы читаются внутри опубликованных интервалов без экстраполяции.

## Наземная сеть и КРСДБ

Оба маршрута используют один Python API полной внешней библиотеки:

| Маршрут | Вход | Результат |
| --- | --- | --- |
| Земля–Земля, `AriadnaEopProgram` | Исполненные сетевые сканы, ITRF-координаты/скорости станций, EOP C04, JPL | Задержки баз и центральные производные xp/yp/UT1 для GLS оценки ПВЗ |
| Космос–Земля, `AriadnaSpaceProgram` | Исполненные сканы, фактические положения/скорости L3, наземные станции, EOP C04, JPL | Задержки и UVW для генератора visibility/image и отдельного uv_geometry/uv_beam |

`plugins/science/astrometry/ariadna.py` вызывает библиотеку, сериализует
коэффициенты и проверяет результат. Общий `ariadna_cfx.py` формирует CFX и
проверяет временное покрытие EOP. Наземный `ariadna_eop.py` изменяет входные
xp/yp/UT1 и для каждого члена производной вызывает полную ARIADNA.
Положения наземных станций в небесной системе, задержки и соответствующие
поправки рассчитывает внешняя библиотека.

`plugins/science/spacecraft/ariadna_orbit.py` передаёт реальные отсчёты L3
через временный SCF. Native `orbit_interp` использует геоцентрические
небесные XYZ непосредственно и получает скорость/ускорение как производные
собственного сплайна положений. Это предположение внешней модели записывается
в provenance. Входная телеметрия должна явно объявлять s, km, km/s;
`orbit_frame=GCRS`. Имя космической станции в закреплённом API — `RASTRON`;
это обозначение входа библиотеки, а не автоматический выбор миссии аппарата.

Пример вызова низкоуровневого коннектора КРСДБ:

```python
from mission_planner.plugins.science.spacecraft.ariadna_orbit import AriadnaSpaceProgram

scans = [a for a in execution.executed_actions if a.kind == "science_scan"]
program = AriadnaSpaceProgram(execution, scans)
polynomials = program.calculate()
baseline = program.baseline(polynomials, source_id, ground_station_id, time_s)
# baseline: delay_s, u_s, v_s, w_s; все значения в секундах.
```

Для обычного сценария эти вызовы выполняют L4 движки. Общая конфигурация
`science.delay_model`: `engine=ariadna`, `ephemeris_path`, `eop_path`,
`stations`, `block_s`, `sample_s`, `degree`. В `stations[station_id]` нужны
`name`, `velocity_m_per_year`, `coordinate_epoch_mjd`, `axis_offset_m`, `mount`;
ITRF положение берётся из `config.stations[*].ecef_m`.
Наземная оценка ПВЗ дополнительно требует положительные
`derivative_steps={xp_rad, yp_rad, ut1_s}`. КРСДБ требует `orbit_frame=GCRS`
и положительный `orbit_max_gap_s`; `tropo` по умолчанию true.

Программа сначала отбирает исполненные сканы, пригодные интервалы и станции.
Для них рассчитываются полиномы, затем `uvw_lambda = uvw_seconds * frequency_hz`.
В visibility применяется квадратура по времени и полосе; geometry-only
использует середину интервала и не вычисляет noise/image/covariance.
Запись наблюдения сохраняет `delay_s`, `delay_model=ariadna` и UVW;
`arrays.delay_polynomials` сохраняет исходные коэффициенты, а
`provenance.delay_model` — версии, hashes, настройки и покрытие орбиты.

## Покрытие, кэш и проверка

Native сетке нужны узлы за границами скана:
`padding = max(ceil(block_s / sample_s - 1e-9), 10) * sample_s`.
Правый край также округляется вверх на сетку `sample_s`.
L3 должен покрывать весь этот интервал; при недостатке покрытия или слишком
большом промежутке между отсчётами запрос отклоняется до native вызова.
Экстраполяции орбиты и самостоятельного вычислителя задержек нет.
Для КРСДБ начало скана в UTC должно быть целосекундным: округление меняло бы
начало интегрирования хода часов борта в API библиотеки. Внутри скана можно
читать полиномы в дробные моменты.

Native модель использует собственные станционные каталоги, стандартные
метеорологические допущения и поддерживаемые поправки. Формальная ПВЗ-оценка
условна на этих входах. Один запрос содержит сканы в пределах трёх календарных
дат; leap second отклоняется. Длительные программы требуют организации окон.

Хеши EOP, JPL и станционных каталогов входят в ключ L1 cache. Изменение файла
по тому же пути вызывает новую оценку; изменение входов в ходе расчёта
запрещает публикацию результата, а при продолжении поиска — использование
прежнего checkpoint. Без выбранного L4 файлы ARIADNA не открываются.

Пройдены реальные короткие контроли обеих баз и наземные EOP/GLS проверки.
Связка GDS → SOAP → ARIADNA → visibility → image также проверена на малом
синтетическом задании: 2 измерения, ранг 4 для 9 пикселей,
`identifiable=false`. Это проверка работоспособности маршрута, не научная
или аппаратная приёмка P1/P3. Receipts:
`build/certification/ariadna-svlbi/{space-control,planner-control}.json`;
тесты — `tests/astrometry/test_eop_forward.py`, `tests/test_ariadna_svlbi.py`,
`tests/astrometry/test_ariadna_input_identity.py`.
