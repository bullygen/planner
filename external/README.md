# Внешние зависимости

Здесь находятся Git checkout `optimization/gds/`, `spacecraft/soap/`,
`astrometry/interferometer_delay_model/`, Python-библиотека
`spacecraft/soap_adapter/`, packaging `astrometry/ariadna/` и
каталог `dependency_manifests/` с декларациями версий. Каждый checkout
имеет `.git`, известный origin и exact commit из [sources.lock.json](dependency_manifests/sources.lock.json).
Исходники не подменяются копией без истории или каталогом `/tmp`.

| Файл в `dependency_manifests/` | Назначение |
|---|---|
| [sources.lock.json](dependency_manifests/sources.lock.json) | URL, commits и SOAP reference с ожидаемым результатом validation |
| [requirements.lock](dependency_manifests/requirements.lock) | Python-зависимости приложения и проверок |
| [requirements-build.lock](dependency_manifests/requirements-build.lock) | Инструменты сборки |
| [requirements-docs.lock](dependency_manifests/requirements-docs.lock) | Генератор документации |
| [requirements-training-cpu.lock](dependency_manifests/requirements-training-cpu.lock) | CPU PyTorch и зависимости обучения |
| [soap-assets.lock.json](dependency_manifests/soap-assets.lock.json) | Обязательные SHA-256 native библиотек SOAP и справочный снимок прежних научных данных |

Манифесты входят в Git приложения. Пути assets — от runtime-каталога SOAP.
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

GDS импортируется из установленного `asc-gds==0.2.0`. Обычный wheel
собирается штатным backend из чистого закреплённого checkout;
[публичный API](../docs/development/upstream/gds/README.md).
Python API SOAP поставляется отдельным wheel `asc-soap-adapter` из
`external/spacecraft/soap_adapter`; он работает без установки планировщика.
Сборка: `python scripts/dependencies.py soap-adapter-wheel`.
SOAP выполняется из `data/system/simulators/soap/build/soap`. Его установленный код лежит в `external/spacecraft/soap_runtime`, а
input assets и history — в `data/system/simulators/soap`. Пользовательские `Files/`
можно заменять; [soap-assets.lock.json](dependency_manifests/soap-assets.lock.json)
строго закрепляет только библиотеки `libs/`. Фактические хеши данных
сохраняются при сертификации и в паспортах расчётов.
`SoapSimulator()` не проверяет сеть и не обновляет версии при запуске приложения.
SOAP reference сверяется с Git blob и SHA-256; его результат validation и проверки повторяемости описаны в
[приёмке SOAP](../docs/development/upstream/soap/CERTIFICATION.md).

Системный toolchain и пакеты устанавливаются в build/setup контейнер.
Команды Python выше также выполняются там либо в проектном virtualenv;
системный Python хоста не модифицируется.

`dependency_manifests/container-bootstrap.lock` закрепляет uv/pip для установки
Python 3.12.12 внутри существующего Ubuntu-контейнера.
[Установка и запуск в tmux](../docs/deployment/SERVER.md).

`dependency_manifests/requirements-container-build.lock` закрепляет CMake/Ninja
для этого venv независимо от версии системного CMake Ubuntu.

`spacecraft/soap_runtime/` — генерируемая установка, исключённая из Git.
Она содержит подготовленные C++ исходники, `build/soap`, `libs`, `previous`
и status/receipts. Данные и история SOAP находятся отдельно в `data/`.
