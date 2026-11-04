# Python-интерфейс SoapAdapter

[SOAP](../README.md) · [Payload и единицы](PAYLOAD.md)

Планировщик обращается к SOAP через `SoapAdapter.run(SimulatorRequest)`.
Адаптер управляет установленной C++ программой из `soap_development`,
подготавливает входы, изолирует каталоги, обрабатывает отмену и возвращает
`SimulationResult`. C++ исходники и физические алгоритмы принадлежат внешнему
модулю. Вызовы Python API не устанавливают и не обновляют зависимости.

## Запросы

```python
from mission_planner.plugins.twin.soap_adapter import SoapAdapter, SoapSimulator
from mission_planner.ports.simulator import SimulatorRequest

adapter = SoapAdapter(SoapSimulator(root="data/system/simulators/soap", auto_update=False))
result = adapter.run(SimulatorRequest(
    simulator="soap", operation="validate", payload=payload))

result = adapter.run(SimulatorRequest(
    simulator="soap", operation="propagate", payload=payload,
    options={"timeout_seconds": 120}))
```

`payload` — полный вход выбранной версии SOAP. Команды `stop`, `scan`,
`slew`, `dump` задаются через `SoapAction` и `options.actions`; описание полей
и единиц находится в [контракте payload](PAYLOAD.md). Неверная операция,
неизвестные options и неверные единицы отвергаются до исполнения.

`capabilities()` возвращает доступные операции и состояние установки.
`stateful=false`, `checkpoint_restore=false`, `prefix_replay=true`:
для перехода из заданной истории исполняется её prefix от исходной эпохи.
Сохранённый результат или его кэш не заменяет состояние вычислительного процесса.

## Установка

Код Python-адаптера находится в `src/mission_planner/plugins/twin/soap_adapter`.
Единственный исходный репозиторий двойника — `external/soap` с URL
`https://github.com/afraerman/soap_development`. Установку выполняет
`SoapAdapter.install`; CLI передаёт ему source lock, asset manifest и runtime root:

```bash
python scripts/dependencies.py sync
python scripts/dependencies.py soap --prepare-only --data-root /data
# Предоставить входы в /data/system/simulators/soap/Files.
python scripts/dependencies.py soap --data-root /data
```

В runtime находятся `source`, `build`, `Files`, `libs`, `history`, `previous`.
`Files` содержит пользовательские научные входы; `libs` берётся из закреплённого
SOAP checkout. Их идентичность проверяется при установке и вычислениях.
`--prepare-only` позволяет подготовить установку до предоставления больших
входных файлов. Активация выполняется после проверок; повторная попытка
использует подготовленную сборку, если её источник и содержимое совпадают.

Внешние компоненты, объявленные CMake самого SOAP, обслуживаются его сборкой.
Приложение не содержит отдельных checkout и source pins этих компонентов.
Toolchain и системные требования выбранного SOAP поставляет среда модуля.

## Результаты

`SimulationResult` содержит статус, issues конкретного запроса, final state,
artifacts, request/run ID и provenance. Исходные входы и выходы находятся
в отдельном каталоге каждого запуска. Timeout, отмена или завершение C++
процесса не должны завершать Python-процесс планировщика.

Табличные данные читаются потоком. Неполная сетка, нечисловые значения,
нарушение ориентации или отсутствующая телеметрия сохраняются как ошибка
или неизвестный результат соответствующего измерения. Успешный процесс
сам по себе не подтверждает выполнение команд и физическую допустимость.

Повторяемость проверяется одинаковыми запросами через этот же Python API:
[проверки и результаты](../CERTIFICATION.md). Реальные динамические запуски
выполняются в подготовленной среде; локальные проверки соблюдают
`python3 scripts/local_check.py -- ...` и заданные ограничения ресурсов.
