# Внешние зависимости

APS использует исходные репозитории GDS, SOAP и ARIADNA. В `dependency_manifests/sources.lock.json` указаны их адреса и закреплённые коммиты. Каждый исходный каталог сохраняет историю Git. В `spacecraft/soap_adapter/` находится Python-пакет для SOAP, в `astrometry/ariadna/` — файлы сборки обёртки ARIADNA.

| Файл | Назначение |
| --- | --- |
| [sources.lock.json](dependency_manifests/sources.lock.json) | Исходники и ожидаемый результат проверки эталона SOAP |
| [requirements.lock](dependency_manifests/requirements.lock) | Зависимости библиотеки и научных расчётов |
| [requirements-app.lock](dependency_manifests/requirements-app.lock) | Зависимости приложения |
| [requirements-build.lock](dependency_manifests/requirements-build.lock) | Инструменты сборки Python-пакетов |
| [requirements-training-cpu.lock](dependency_manifests/requirements-training-cpu.lock) | PyTorch и обучение на CPU |
| [soap-assets.lock.json](dependency_manifests/soap-assets.lock.json) | Контрольные суммы библиотек SOAP и справочные сведения о научных данных |

## Проверить и обновить зависимость

Из корня APS в проектном окружении проверьте состояние исходников. Команда `sync` получает закреплённые коммиты и останавливается, если в каталоге есть локальные изменения.

```bash
python3 scripts/local_check.py -- python3 scripts/planner/dependencies.py status
python3 scripts/local_check.py -- python3 scripts/planner/dependencies.py sync
```

При смене выпуска обновите коммит, а для SOAP также тег. Соберите нужные пакеты, выполните тесты и сравните выход нативной модели с эталоном. Сохраните сведения об исходниках и результат сравнения.

GDS поставляется как `asc-gds==0.2.0`. Соберите wheel из закреплённого репозитория. [Python API GDS](../docs/planner/external_modules/GDS.md)

Для сборки независимого пакета `asc-soap-adapter` выполните из корня APS команду ниже. Готовый wheel появится в `build/wheels`.

```bash
python3 scripts/local_check.py -- .venv/bin/python -I scripts/planner/dependencies.py soap-adapter-wheel
```

Штатная установка SOAP хранит исполняемый файл в `external/spacecraft/soap_runtime/build/soap`. Там же находятся исходники, библиотеки, предыдущая сборка и сведения об установке. Данные и история расчётов находятся в `system/simulators/soap` каталога данных приложения. Пользователь может заменить таблицы `Files/`. При запуске сохраняются сведения о фактических входах. Воспроизведение использует входы сохранённого запуска. [Установка и проверка SOAP](../docs/planner/external_modules/SOAP.md)

В контейнере `container-bootstrap.lock` закрепляет uv и pip для Python 3.12.12, а `requirements-container-build.lock` — CMake и Ninja. Команды установки выполняйте в контейнере или в проектном окружении. [Установка и запуск приложения](../docs/app/deployment/CONTAINER.md)
