# Внешние библиотеки и данные

Приложение, внешние вычислительные библиотеки, их исполняемые установки
и научные входы — разные части поставки. Наличие Python-импорта ещё не
означает, что размещены эфемериды или подготовлен внешний симулятор.

## Где что находится

| Часть | Место и назначение |
| --- | --- |
| Код планировщика | `src/planner`, в рабочей среде — установленный wheel |
| GDS | Исходники `external/optimization/gds`; приложение использует Python API установленного `asc-gds` |
| SOAP | Исходники `external/spacecraft/soap`; исполняемая установка отдельно в `external/spacecraft/soap_runtime` |
| SoapAdapter | Самостоятельный Python-пакет из `external/spacecraft/soap_adapter` |
| ARIADNA | Внешние исходники в `external/astrometry/interferometer_delay_model`, рецепт упаковки — `external/astrometry/ariadna` |
| Закреплённые версии и требования | `external/dependency_manifests` |
| Собранные пакеты и записи их происхождения | `build/wheels` |
| Научные входы, проекты и результаты | Каталог данных, выбранный оператором |

Код SOAP используется через SoapAdapter. Для задержек подключается полная
ARIADNA; отсутствие её входов не заменяется другой формулой в планировщике.
Штатное планирование не включает научную генерацию автоматически.

## Состояние исходников и получение версий

Команды выполняются из корня checkout выбранным Python-интерпретатором:

```bash
python scripts/planner/dependencies.py status
python scripts/planner/dependencies.py sync
```

`status` сравнивает наличие checkout, его origin, выбранную ревизию и
отслеживаемые изменения с декларацией. Возвращаются состояния `missing`,
`mismatch` или `locked`. Проверка не устанавливает библиотеки и не
подтверждает работоспособность их бинарных модулей.

`sync` получает только указанные в декларации версии и переключает checkout
на них. Неверный origin или изменённые отслеживаемые исходники приводят к
отказу; такие правки не перезаписываются автоматически. Источники научной
части включаются явно:

```bash
python scripts/planner/dependencies.py status --with-science
python scripts/planner/dependencies.py sync --with-science
```

Нужные версии задаёт `sources.lock.json`, а не случайный последний коммит
удалённого репозитория. Машинные идентификаторы сохраняются в файлах поставки;
переписывать их в команды оператора не требуется.

## Сборка и установка Python-пакетов

Эти низкоуровневые команды предполагают подготовленную среду сборки:
компилятор, CMake и Python-требования из файлов `requirements-build.lock`
и соответствующей инструкции установки. Вариант `--no-index` не получает
зависимости из сети: они должны быть уже установлены или доступны в каталоге
wheel. Полную подготовку выполняет контейнерный установщик.

```bash
python scripts/planner/dependencies.py wheel
python scripts/planner/dependencies.py soap-adapter-wheel
python -m pip install --no-index --find-links build/wheels asc-gds asc-soap-adapter
```

`wheel` собирает GDS, `soap-adapter-wheel` — адаптер. После сборки нужно
установить полученные пакеты именно в среду, которой пользуются приложение
и workers. Файл wheel рядом с проектом сам по себе не меняет работающий
интерпретатор. Готовые установщики выполняют эту последовательность внутри
своей новой среды и проверяют результат.

Из Python можно проверить расположение и версии без запуска модели:

<!-- example: runnable installed_dependency_versions -->
```python
from importlib.metadata import version
import gds
import soap_adapter

print('GDS:', version('asc-gds'))
print('SoapAdapter:', version('asc-soap-adapter'))
assert gds.__file__ and soap_adapter.__file__
```

Эта проверка относится к импорту пакетов. Для готовности SOAP нужны
дополнительные файлы и состояние его установки.

## Установка SOAP и научные входы

APS закрепляет релиз SOAP v0.2.3 и собирает его в отдельном рабочем
каталоге. Силу и момент от давления света можно рассчитывать по полигонам.
Геометрия `hdf5_file` и параметры трассировки `solar_pressure_holds` и
`max_reflections` требуют внешнего SRP и в этой сборке отклоняются.
CSPICE и SOFA используются для эфемерид и астрометрии, HiGHS — для
распределения импульса двигателей при разгрузке.

Параметр `--soap-root` задаёт код и бинарник, `--data-root` — общий каталог
данных приложения. В переносимом хранилище установочные таблицы находятся в `projects/model-inputs/models/soap/Files`. Вычислительные входы закрепляются в CAS проекта.
Исполняемую установку нельзя поместить внутрь этого общего каталога данных.

```bash
python scripts/planner/dependencies.py soap --prepare-only --data-root data
python scripts/planner/dependencies.py verify-assets --data-root data
python scripts/planner/dependencies.py soap --data-root data
```

Первый вызов подготавливает установку без обязательного завершения научных
входов. `verify-assets` проверяет файлы. Последний вызов выполняет обычный
путь установки/проверки через публичный адаптер. `--rebuild` выбирается явно,
когда нужна пересборка; оно не является обычным способом прочитать состояние.
Подробный состав `Files`, каталогов модели и проверок описан в
[руководстве SoapAdapter](../external_modules/SOAP.md).

Состояние можно прочитать без исполнения программы аппарата:

<!-- example: runnable installed_soap_status -->
```python
from soap_adapter import SoapAdapter

status = SoapAdapter().status()
print(status['state'])
assert 'runtime' in status
```

`READY` характеризует проверенную установку для её программного контракта.
Оно не удостоверяет научную пригодность новой орбиты, геометрии или всей миссии.

## Полная ARIADNA

Для научных задержек отдельно подготавливаются полная ARIADNA, её каталоги,
данные ориентации Земли и планетные эфемериды:

```bash
python scripts/planner/dependencies.py sync --with-science
python scripts/planner/dependencies.py ariadna-wheel
python -m pip install --no-index --find-links build/wheels asc-ariadna-runtime
```

`ariadna-wheel` использует закреплённые внешние исходники и штатный рецепт
упаковки. В научной конфигурации задаются настоящие `ephemeris_path`,
`eop_path` и сведения о станциях; для космического случая передаётся траектория.
Установка Python-пакета не создаёт отсутствующий файл JPL.
API, область времени и входы описаны в [главе ARIADNA](../external_modules/ARIADNA.md).

## Необязательные библиотеки примеров

Внешние MuJoCo и PPO/Gym относятся к соответствующим учебным расширениям,
а не ко всем запускам приложения. Их состав указан в [инструкциях L3](../L3_simulator/external.md)
и [L5](../L5_training/external.md). Экспорт Parquet требует дополнительного
`asc-mission-planner[publication]`. Установка этих пакетов не включает
научную генерацию или обучение без явного вызова операции.

На рабочей машине все вычислительные проверки и сборки выполняются через
`scripts/local_check.py` с действующими ограничениями. Большие научные входы
и активные установки не удаляются вместе с повторными сборочными каталогами.

[Исходник команд подготовки](../../../scripts/planner/dependencies.py) ·
[Контейнерная поставка](../../app/deployment/CONTAINER.md).

[Навигация по руководству](../README.md) · [Примеры для блокнота](../TUTORIALS.md).
