# Внешние зависимости

Здесь находятся Git checkout `gds/`, `soap/`, `srp/`, `highfive/`, `highs/` и
каталог `dependency_manifests/` с декларациями версий. Каждый checkout
имеет `.git`, известный origin и exact commit из [sources.lock.json](dependency_manifests/sources.lock.json).
Исходники не подменяются копией без истории или каталогом `/tmp`.

| Файл в `dependency_manifests/` | Назначение |
|---|---|
| [sources.lock.json](dependency_manifests/sources.lock.json) | URL, commits, проверяемые патчи и SOAP reference с ожидаемым результатом validation |
| [requirements.lock](dependency_manifests/requirements.lock) | Python-зависимости приложения и проверок |
| [requirements-build.lock](dependency_manifests/requirements-build.lock) | Инструменты сборки |
| [requirements-docs.lock](dependency_manifests/requirements-docs.lock) | Генератор документации |
| [requirements-training-cpu.lock](dependency_manifests/requirements-training-cpu.lock) | CPU PyTorch и зависимости обучения |
| [soap-assets.lock.json](dependency_manifests/soap-assets.lock.json) | Обязательные SHA-256 native библиотек SOAP и справочный снимок прежних научных данных |

Манифесты входят в Git приложения. Пути патчей внутри `sources.lock.json`
считаются от корня репозитория; пути assets — от runtime-каталога SOAP.
Команды ниже также выполняются из корня репозитория.

```bash
python scripts/dependencies.py sync
python scripts/dependencies.py status
```

Checkout не добавляются в основной Git: воспроизводимая декларация — lock-файл,
как для PyPI пакетов. Изменение зависимости: изменить commit (для SOAP также tag)
в lock, выполнить sync, собрать wheels/native, запустить тесты и native
certification, затем сохранить lock и отчёт проверки в основной Git.
Скрипт отказывается перезаписывать локальные правки внешнего репозитория.

GDS импортируется из установленного wheel, не через `sys.path` в checkout.
Версия `0.1.0+aps.4` включает проверяемые
[патч счётчиков и сборки bindings](patches/gds-search-statistics.patch) и
[callback полного расписания](patches/gds-schedule-validator.patch).
Патч применяется к Git archive в `build/dependencies`, исходный checkout
остаётся неизменным. Полный набор четырёх patches указан в lock;
[сборка и значения счётчиков](../docs/development/upstream/gds/GDS_PATCHES.md).
SOAP выполняется из `data/system/simulators/soap/build/soap`. Его runtime,
input assets и history лежат в видимом `data/`. Пользовательские `Files/`
можно заменять; [soap-assets.lock.json](dependency_manifests/soap-assets.lock.json)
строго закрепляет только библиотеки `libs/`. Фактические хеши данных
сохраняются при сертификации и в паспортах расчётов.
`SoapSimulator()` не проверяет сеть и не обновляет версии при запуске приложения.
SOAP reference сверяется с Git blob и SHA-256; его известный отрицательный
результат validation и парные проверки описаны в
[приёмке SOAP](../docs/development/upstream/soap/CERTIFICATION.md).

Системный toolchain и пакеты устанавливаются в build/setup контейнер.
Команды Python выше также выполняются там либо в проектном virtualenv;
системный Python хоста не модифицируется.

`dependency_manifests/container-bootstrap.lock` закрепляет uv/pip для установки
Python 3.12.12 внутри существующего Ubuntu-контейнера.
[Установка и запуск в tmux](../docs/deployment/SERVER.md).

`dependency_manifests/requirements-container-build.lock` закрепляет CMake/Ninja
для этого venv независимо от версии системного CMake Ubuntu.
