# Внешние зависимости

В [разборе архитектуры](ARCHITECTURE.md) показано, как APS вызывает модели антенны и КА и какие части можно устанавливать отдельно.

GDS, SOAP и Interferometer_Delay_Model имеют собственные репозитории Git. APS хранит [адаптер SOAP](spacecraft/soap_adapter/pyproject.toml), [сборку модуля ariadna](astrometry/ariadna/CMakeLists.txt) из Interferometer_Delay_Model и [дополнительный плагин Decision Transformer](learning/decision_transformer/pyproject.toml).

| Файл | Назначение |
| --- | --- |
| [sources.lock.json](dependency_manifests/sources.lock.json) | Исходники и ожидаемый результат проверки эталона SOAP |
| [requirements.lock](dependency_manifests/requirements.lock) | Зависимости библиотеки и научных расчётов |
| [requirements-app.lock](dependency_manifests/requirements-app.lock) | Зависимости приложения |
| [requirements-build.lock](dependency_manifests/requirements-build.lock) | Инструменты сборки Python-пакетов |
| [requirements-training-cpu.lock](dependency_manifests/requirements-training-cpu.lock) | PyTorch и обучение на CPU |
| [soap-assets.lock.json](dependency_manifests/soap-assets.lock.json) | Контрольные суммы библиотек SOAP и справочные сведения о научных данных |

## Проверить и обновить зависимость

Из корня APS проверьте состояние исходников командой `status`. Для получения закреплённых коммитов используйте `sync`. Она останавливается при изменениях в отслеживаемых файлах. По умолчанию обе команды работают с GDS и SOAP. Добавьте `--with-science`, чтобы включить Interferometer_Delay_Model.

```bash
python3 scripts/local_check.py -- python3 scripts/planner/dependencies.py status
python3 scripts/local_check.py -- python3 scripts/planner/dependencies.py sync
```

При смене выпуска обновите коммит, а для SOAP также тег. Соберите нужные пакеты, выполните тесты и сравните выход нативной модели с эталоном. Сохраните сведения об исходниках и результат сравнения.

Соберите [пакет asc-gds](../docs/planner/external_modules/GDS.md) из закреплённых исходников. Для GDS и адаптера SOAP укажите одинаковые версии каждого пакета в [planner, группа models](../pyproject.toml) и [requirements.lock](dependency_manifests/requirements.lock). Сборка и [проверка поставки](../scripts/app/check_supply_chain.py) сверяют с ними имя и метаданные wheel. Установщик контейнера проверяет контрольную сумму каждого собранного архива GDS и адаптера SOAP перед копированием.

Для сборки независимого пакета `asc-soap-adapter` выполните из корня APS команду ниже. Готовый wheel появится в `build/wheels`.

```bash
python3 scripts/local_check.py -- .venv/bin/python -I scripts/planner/dependencies.py soap-adapter-wheel
```

Для расчёта нужна [установка SOAP](../docs/planner/external_modules/SOAP.md). По умолчанию исполняемый файл находится в `external/spacecraft/soap_runtime/build/soap`. В каталоге данных APS общие таблицы лежат в `projects/model-inputs/models/soap/Files`. Для старых установок поддерживается `system/simulators/soap/Files`. Проект сохраняет выбранные входы для повторного расчёта. История каждого запуска находится в его рабочем каталоге.

В контейнере `container-bootstrap.lock` закрепляет uv и pip для Python 3.12.12, а `requirements-container-build.lock` — CMake и Ninja. Команды установки выполняйте в контейнере или в проектном окружении. [Установка и запуск приложения](../docs/app/deployment/CONTAINER.md)
