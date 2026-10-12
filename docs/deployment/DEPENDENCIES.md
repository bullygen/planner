# Внешние зависимости и их версии

Единственная редактируемая декларация Git-зависимостей —
[`external/dependency_manifests/sources.lock.json`](../../external/dependency_manifests/sources.lock.json). Она содержит URL, exact commit и,
если он есть, tag. PyPI зависимости полностью разрешены в
[`external/dependency_manifests/requirements.lock`](../../external/dependency_manifests/requirements.lock), build tooling — в
[`external/dependency_manifests/requirements-build.lock`](../../external/dependency_manifests/requirements-build.lock).
Версии package API также закреплены в [`pyproject.toml`](../../pyproject.toml).

Все lock-файлы собраны в `external/dependency_manifests/`;
[назначение каждого файла](../../external/README.md) описано рядом с внешними
исходниками. Команды установки используют пути от корня репозитория.

| Зависимость | Установленная версия | Источник |
|---|---|---|
| MSB | 3.1.2 | PyPI `msb_arch` |
| HEALPix | astropy-healpix 2.0.1 | [PyPI](https://pypi.org/project/astropy-healpix/2.0.1/), [исходники Astropy](https://github.com/astropy/astropy-healpix); равновеликие ячейки для отчётов покрытия |
| GDS | 0.1.0+aps.6, commit `25fd7cbece5335f95e9acd97daf370b9ba650fb8` + закреплённые patches | `external/gds`, GitHub bullygen/GDS; [патчи и сборка](../development/upstream/gds/GDS_PATCHES.md) |
| SOAP | v0.2.0, commit `34eda75ac1a18e5ab63a90b88aa619a2bc740a15` | `external/soap`, GitHub afraerman/soap_development |
| SRP | commit `b277e0d51ca01201fe5ba6fcc2897f122354aafd` | `external/srp`, GitHub paulzap/Real-Time-Solar-Radiation-Pressure-Modeling |
| HighFive | v2.9.0, commit `0d0259e823a0e8aee2f036ba738c703ac4a0721c` | `external/highfive`, GitHub BlueBrain/HighFive |
| HiGHS C++ | v1.11.0, commit `364c83a51e44ba6c27def9c8fc1a49b1daf5ad5c` | `external/highs`, GitHub ERGO-Code/HiGHS; ограниченное распределение тяги SOAP |

`external/{gds,soap,srp,highfive,highs}` — Git checkout. В них можно запускать
`git log`, `git remote -v`, `git status`. Код приложения импортирует GDS из wheel;
`sys.path` на external checkout не модифицируется. Native SOAP используется
через `mission_planner.plugins.twin.soap_adapter`, установка находится в видимом
`data/system/simulators/soap`. Старого пакета `modules` и зависимостей от него нет.

`build/metadata/asc_mission_planner.egg-info/` — автоматически создаваемые
метаданные собственного Python-пакета: его имя, версия, зависимости, команды
запуска и список файлов сборки. Они не являются входным lock-файлом и не
редактируются вручную. `setup.py` направляет их в `build/metadata/`; если pip
предоставляет временный каталог метаданных, используется он. В установленном
wheel соответствующие `.dist-info` остаются в `site-packages` окружения.
Generated metadata не входят в Git приложения и контекст контейнерной сборки.

## Получение и проверка исходников

Работоспособность установленной поставки проверяет
`python -I scripts/check_runtime.py`: RECORD wheel, импорты, native GDS и
ресурсное ядро, UI и HTTP на временном хранилище. Исходники и `PYTHONPATH`
не подменяют установленные модули. Нужен установленный wheel, а не editable
install. Установщик внутри контейнера запускает эту проверку из нового venv до
переключения active; [установка, загрузка данных и запуск](SERVER.md).
Альтернативный [Quadlet launcher](QUADLET.md) проверяет конечный runtime image.

Из корня репозитория, внутри build/setup контейнера либо проектного virtualenv:

```bash
python scripts/dependencies.py sync
python scripts/dependencies.py status
```

`sync` выполняет checkout точного commit. Команда отказывается менять repository
с другим origin или локальными tracked edits. Startup веб-сервера и worker не
выполняет `sync`, `git pull`, запрос latest release или скачивание пакетов.

## Сборка GDS

Toolchain: Python 3.12 с headers, C++17 compiler, CMake ≥3.23, Git. SOAP требует
также C++20, pkg-config, jsoncpp и HDF5 development packages. Для Ubuntu/Debian
список apt-пакетов находится в
[`install_soap_build_dependencies.sh`](../../scripts/install_soap_build_dependencies.sh).
Этот скрипт выполняется **внутри build контейнера**. На host проекта эти
библиотеки устанавливать не нужно.

```bash
python -m pip install -r external/dependency_manifests/requirements-build.lock
python scripts/dependencies.py wheel
python -m pip install --no-index --no-deps --find-links build/wheels asc-gds==0.1.0+aps.6
```

Wheel сопровождается `build/wheels/receipts.json`: SHA-256 файла, URL и commit
исходников. Wheel может различаться между toolchain/архитектурами; exact commit
и receipt исключают путаницу между разными сборками. Локальная версия
`+aps.6` отличает закреплённые патчи от исходного upstream пакета. Требование
в `pyproject.toml` и Python lock совпадает с этой версией; перед установкой
приложения нужен собранный wheel, прямой unpatched Git install не подходит.

`external/gds` сохраняется чистым checkout. Скрипт создаёт сборочную копию из
Git archive и применяет patch с проверкой SHA256 в `build/dependencies/`.
Одинаковые исходники сохраняют timestamps для продолжения прерванной сборки.
По умолчанию работает один compiler process, LTO отключён; сервер задаёт
`CMAKE_BUILD_PARALLEL_LEVEL` через `BUILD_JOBS`. Binding-код разделён на небольшие
файлы и использует `-O1` в Release GCC/Clang; вычислительное ядро сохраняет
Release `-O3`. Подробности: [GDS_PATCHES.md](../development/upstream/gds/GDS_PATCHES.md).

## SOAP inputs и статические библиотеки

`Files/` содержит предоставленные научные входы: EGM, SPICE ephemeris/kernel,
OEM orbit и spacecraft geometry. Для нового сервера скопируйте содержимое
`data/system/simulators/soap/Files/` в такой же относительный каталог server
data root **после установки зависимостей и сборки SOAP**. Входы не скачиваются
и не заменяются фиктивными данными; имеющиеся файлы установщик не меняет.

`libs/` содержит SOFA/CSPICE headers и static libraries, уже включённые в
закреплённый Git checkout `external/soap`. Команда сборки проверяет их hashes
и автоматически копирует в runtime `libs/`; вручную переносить библиотеки не
нужно. [`soap-assets.lock.json`](../../external/dependency_manifests/soap-assets.lock.json)
фиксирует отдельно пути `Files/` и `libs/`. Хеши `libs/` обязательны; записи
`Files/` описывают исторический комплект и не ограничивают пользовательские
данные. Для `libs/cspice/include/f2c.h`
используются байты Git checkout (LF), а не прежней локальной копии (CRLF);
содержимое заголовка совпадает. Текущий комплект библиотек — Linux x86-64;
другой ABI требует пересборки SOFA/CSPICE и явного обновления manifest.

Низкоуровневый порядок для проектного venv/build контейнера после `sync`
(в серверном контейнере используйте shell-команды из [SERVER.md](SERVER.md)):

```bash
python scripts/dependencies.py soap --prepare-only --data-root /data
# Теперь скопируйте данные в /data/system/simulators/soap/Files/.
python scripts/dependencies.py soap --data-root /data
```

`--prepare-only` собирает бинарник в `.prepared-build/candidate/` без проверки
`Files/` и без native certificates; отсутствие данных не является ошибкой.
Обычный вызов `soap` проверяет inputs и сертифицирует подготовленный бинарник
без повторной компиляции, затем атомарно активирует его. При изменении lock
или повреждении бинарника нужна новая сборка, которую команда выполнит сама.
Непроверенный бинарник не выдаётся за активный SOAP. Повторная сертификация
после исправления входов использует ту же сборку.
`verify-assets` проверяет библиотеки и наличие обязательных непустых входов,
возвращая фактические размеры и хеши `Files/`, без сравнения с прежними данными.

Для явной повторной сборки той же версии добавьте `--rebuild`. CMake получает
SRP, HighFive и HiGHS из `external/`, а `FETCHCONTENT_FULLY_DISCONNECTED=ON` запрещает
скрытые загрузки. Профиль CPU отключает GUI, CUDA, OptiX и встроенную Python
визуализацию SRP. Встроенные Catch2 tests SOAP не собираются; вместо этого перед
активацией выполняются native parser, negative-input и short-physical
certificates адаптера. Это разные виды проверки, они не объявляются
полной научной приёмкой.

HiGHS статически линкуется в SOAP. Runtime не ищет его в скрытом окружении.
По умолчанию CMake использует два параллельных задания; число можно задать
`CMAKE_BUILD_PARALLEL_LEVEL`. Неудачная явная `--rebuild` сохраняет staging
для диагностики; рабочая версия заменяется только после всех сертификатов.
Новые проверки расхода/импульса и инерции описаны в [PROPULSION.md](../scenarios/spacecraft/PROPULSION.md).

`status.json` содержит exact commits и SHA-256 executable; `build/certification/`
сохраняет inputs и outputs native проверок. Компиляционные default paths ведут
в постоянный runtime root, а не в удаляемый staging. Активация атомарная;
предыдущая сертифицированная установка доступна через `SoapSimulator.rollback()`.

### Пользовательские данные и выбор EGM96

Расположение зависимостей относительно корня репозитория:

| Что | Где |
| --- | --- |
| Рабочие научные данные SOAP | `data/system/simulators/soap/Files/` или `<APS_DATA_ROOT>/system/simulators/soap/Files/` |
| Установленные SOFA/CSPICE | `data/system/simulators/soap/libs/` |
| Исходники внешних библиотек | `external/soap/`, `external/srp/`, `external/gds/`, `external/highfive/`, `external/highs/` |
| URL, версии и commits | `external/dependency_manifests/sources.lock.json` |
| Python-зависимости | `external/dependency_manifests/requirements*.lock`; установка в `build/container/active/venv/` |
| Хеши библиотек и справочный снимок прежних данных | `external/dependency_manifests/soap-assets.lock.json` |

`Files/` — пользовательские данные. Другая редакция EGM2008 или другая
модель в совместимом формате принимается без изменения lock-файлов и
переустановки пакетов. Перед проверкой остановите расчёты, замените файлы
и выполните `bash deploy/container-install.sh --finalize-soap`.
Новые хеши сохраняются как `active.certification_inputs` в SOAP `status.json`;
изменение входов требует повторной проверки готового бинарника, но не сборки.
При неудаче прежняя запись сертификации сохраняется; сами пользовательские
данные при этом автоматически не откатываются.

Для стандартных certificates нужны `EGM2008.dat`, `eop.txt`, `naif0012.tls`,
`de440.bsp`, `gm_de440.tpc`, `2015_2020_2025_igrf.dat`. Исторические
`EGM2008_new.dat`, `EGM96.dat`, OEM-орбита и геометрия не обязательны для
установки: они нужны лишь сценариям, которые их используют. Формат входов
должен поддерживаться SOAP; native certificates выполняются на предоставленных
данных. Расширение `.dat` само по себе не определяет пригодность модели.

Модель для конкретного сценария выбирается в
`scenario.config.soap_payload.filenames.input.egm_path`. Чтобы выбрать EGM96,
скопируйте её в runtime `Files/EGM96.dat` и дополните существующий SOAP JSON:

```json
{
  "filenames": {
    "input": {
      "egm_path": "EGM96.dat"
    }
  }
}
```

Это фрагмент `soap_payload`, остальные параметры сценария сохраняются.
Относительное имя сначала разрешается рядом с входным JSON, затем в runtime
`Files/`; абсолютный путь также поддерживается адаптером. Файл по умолчанию
для сценариев без `egm_path` и для стандартных certificates — `EGM2008.dat`.
Если вместо него положить EGM96 под тем же именем, SOAP прочитает именно эти
коэффициенты; название файла не задаёт модель гравитации. Явный `egm_path`
позволяет сохранить понятное имя и выбирать разные модели в разных сценариях.

Native SOAP ожидает текстовые строки из шести числовых колонок:
`n m Cnm Snm sigma_C sigma_S`. Количество используемых гармоник задаётся
`soap_payload.forces.gravity_order` и должно покрываться выбранным файлом.
Смена модели меняет физические входы расчёта; фактические хеши входят в его
паспорт и ключ кеша. Короткие certificates проверяют работу программы,
но не являются научной приёмкой новой модели.

## Обновление

1. Измените commit/tag в `external/dependency_manifests/sources.lock.json` и выполните `sync`/`status`.
2. Соберите новые wheels и SOAP; выполните тесты и native certificates.
3. Пересоберите image, сохранив lock-файлы, wheel receipts и image digest.
4. Запустите новый image на прежнем `/data`; проверьте health, reopen проекта и
   контрольный расчёт. Отдельный run нужен при смене версии физической модели.

Рабочий процесс не изменяет dependency lock. Cache key и RunManifest содержат
версии PyPI, source lock, hashes локального кода и фактических GDS/SOAP binaries.
Поэтому результат другой сборки не выдаётся как ранее вычисленный результат.

Точечные поправки к pinned SOAP применяются только при сборке и имеют SHA256 в `external/dependency_manifests/sources.lock.json`. Причина, границы изменения и нативные проверки описаны в [SOAP_PATCHES.md](../development/upstream/soap/SOAP_PATCHES.md).

Для схем библиотечных процедур добавлен `jsonschema==4.25.1`. Его зависимости
`attrs`, `jsonschema-specifications`, `referencing`, `rpds-py` закреплены в том же
`external/dependency_manifests/requirements.lock`; отдельной скрытой установки
не требуется. Обновление runtime образа устанавливает этот lock. Схемы проекта
проверяются без загрузки URL или файлов из `$ref`.
