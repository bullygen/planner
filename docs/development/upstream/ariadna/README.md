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

`external/python/ariadna` — рецепт Linux wheel с исходными Python bindings,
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

`plugins/science/ariadna.py` вызывает библиотеку, сериализует коэффициенты
и проверяет результат. Процессная инициализация эфемерид сериализована.
`ariadna_eop.py` формирует CFX исполненных сканов и центральные производные
по xp, yp и UT1 через повторные полные расчёты с изменёнными EOP-входами.
Самостоятельной формулы задержки в планировщике нет.

Native модель использует собственные станционные каталоги, стандартные
метеорологические допущения и поддерживаемые поправки. Формальная ПВЗ-оценка
условна на этих входах. Текущий EOP адаптер ограничивает один запрос тремя
календарными датами и отклоняет сканы через leap second; длительные программы
требуют дальнейшей организации окон. Подключение UVW к всему imaging/SVLBI
маршруту ещё не завершено.

Короткие наземный и космос–Земля контроли полного API с DE440t и данными upstream CFX/SCF прошли:
`build/certification/ariadna-api/native-control.json` и `native-space-control.json`. Это проверка исполнения
и единиц интерфейса, а не научная или аппаратная приёмка P1/P3.
