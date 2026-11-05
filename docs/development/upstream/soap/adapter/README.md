# Python-интерфейс SoapAdapter

[SOAP](../README.md) · [Payload и единицы](PAYLOAD.md)

Планировщик обращается к SOAP через `SoapAdapter.run(SimulatorRequest)`.
Адаптер управляет установленной C++ программой из `soap_development`,
подготавливает входы, изолирует каталоги, обрабатывает отмену и возвращает
`SimulationResult`. C++ исходники и физические алгоритмы принадлежат внешнему
модулю. Вызовы Python API не устанавливают и не обновляют зависимости.

## Запросы

```python
from soap_adapter import SoapAdapter, SoapAction, SimulatorRequest

adapter = SoapAdapter(root="external/spacecraft/soap_runtime",
                      data_root="data/system/simulators/soap")
validation = adapter.validate(payload, native=True, request_id="input-check")
result = adapter.propagate(payload, timeout_seconds=120, request_id="calculation")

# Тот же вызов в сериализуемой форме:
result = adapter.run(SimulatorRequest(
    simulator="soap", operation="propagate", payload=payload,
    options={"timeout_seconds": 120}))

# Для payload с горизонтом 3 s — одна команда удержания:
result = adapter.propagate(payload, actions=[SoapAction.stop(0., 3.)])
records = adapter.history()
repeated = adapter.replay(result.run_id)
```

`payload` — полный вход выбранной версии SOAP. Команды `stop`, `scan`,
`slew`, `dump` задаются через `SoapAction` и `options.actions`; описание полей
и единиц находится в [контракте payload](PAYLOAD.md). Неверная операция,
неизвестные options и неверные единицы отвергаются до исполнения.

`capabilities()` возвращает доступные операции и состояние установки.
`stateful=false`, `checkpoint_restore=false`, `prefix_replay=true`:
для перехода из заданной истории исполняется её prefix от исходной эпохи.
Сохранённый результат или его кэш не заменяет состояние вычислительного процесса.

| Метод | Контракт |
| --- | --- |
| `status()` | Состояние установки, active receipt и доступность исполняемого файла |
| `validate(payload, native=False)` | Только проверка входа; не требует установленного C++ runtime |
| `validate(payload, native=True)` | Проверка входа через C++ parser; учитывается как native-вызов |
| `propagate(payload, actions=None, timeout_seconds=300)` | Исполнение payload; явный список `actions` заменяет его команды |
| `run(request)` | JSON envelope версии 1.0 или `SimulatorRequest` из этого пакета |
| `history()` / `replay(run_id)` | Сохранённые результаты / новый запуск с `parent_run_id`; старые файлы не меняются |
| `rollback()` | Явная активация предыдущей проверенной установки |

Методы расчёта принимают `cancelled`, функцию без аргументов. Значение `True`
останавливает группу процессов; статус — `CANCELLED`. `timeout_seconds`
задаёт wall time процесса, статус превышения — `TIMEOUT`. Конструктор и импорт
не запускают установку. Ошибки envelope/options имеют тип `SoapAdapterError`
с полями `code`, `message`, `details`; физическая недопустимость и ошибки
исполнения отражаются в `SimulationResult`.

Приложение использует свой нейтральный `mission_planner.ports.simulator`
контракт через небольшой L3-коннектор. Он преобразует request/result и
подключает счётчик бюджета к `SoapSimulator(before_native_call=callback)`.
Сам внешний пакет не импортирует планировщик. Для независимого приложения
этот callback позволяет запретить запуск до создания дочернего процесса.

## Реализация вычислительного модуля

SoapAdapter готовит свою runtime-сборку из закреплённого `soap_development`.
Подготовка временной C++ копии принадлежит адаптеру; checkout внешнего repo
сохраняется. В паспорте `source_policy=adapter-managed`, hashes фактических
исходников, рецепта и бинарного файла. Это идентификатор реализации модуля,
а не утверждение о побайтовом совпадении бинарника с чистой upstream сборкой.
Планировщик использует только Python request/result API.

Сборка сохраняет готовые объекты после прерывания и проверяет исходники перед
продолжением. Имеющийся бинарник допускается к повторной проверке только при
совпадении его hash с receipt и всех C++ исходников с текущей реализацией
адаптера. До прохождения проверок кандидат не активируется.

## Установка

Код Python-адаптера находится в `external/spacecraft/soap_adapter/src/soap_adapter`.
Он поставляется отдельным wheel `asc-soap-adapter==0.2.0`, с зависимостями
NumPy/SciPy. Для установки Python API без планировщика:

```bash
python -m pip install ./external/spacecraft/soap_adapter
```

Единственный исходный репозиторий двойника — `external/spacecraft/soap` с URL
`https://github.com/afraerman/soap_development`. Установку выполняет
`SoapAdapter.install`; CLI передаёт ему source lock, asset manifest и runtime root:

```bash
python scripts/dependencies.py soap-adapter-wheel
python -m pip install --no-index --no-deps --find-links build/wheels asc-soap-adapter==0.2.0
python scripts/dependencies.py sync
python scripts/dependencies.py soap --prepare-only --data-root /data
# Предоставить входы в /data/system/simulators/soap/Files.
python scripts/dependencies.py soap --data-root /data
```

Пути установки и данных независимы:

- `root` / `MISSION_PLANNER_SOAP_ROOT` — установленный код; локально
  `external/spacecraft/soap_runtime`. Здесь находятся `source`, `build`, `libs`,
  `previous`, status и receipts проверки установки.
- `data_root` — входы и I/O конкретного модуля; для планировщика
  `<MISSION_PLANNER_DATA>/system/simulators/soap`. Здесь только `Files` и
  `history`; эфемериды ARIADNA отдельно в `data/system/science/ariadna`.

Каталог исполняемой установки запрещено размещать внутри каталога данных.
`SoapAdapter.install(..., runtime=..., data_root=...)` получает оба пути явно.
CLI принимает `--soap-root` и `--data-root` (последний — корень данных всего
приложения). Вызовы API не устанавливают и не обновляют зависимости.

`Files` содержит пользовательские научные входы. `libs` берётся из
закреплённого SOAP checkout и хранится с кодом. `--prepare-only` готовит
установку до предоставления входов; активация выполняется после проверок.
Сборочная копия `source` относится к коду адаптера и не находится в `data`.
Обычные запуски записывают inputs, outputs и receipts в `data_root/history`.

Для явного переноса существующей совмещённой установки:

```bash
python scripts/dependencies.py relocate-soap --data-root data
python scripts/dependencies.py soap --data-root data
```

Перенос проверяет binary hash, сохраняет входы/историю и поддерживает возврат
файлов при ошибке. Исторические input/result/provenance JSON не переписываются.
В контейнерах установка кода монтируется отдельно от `/data`; web/worker
читают её, а сборщик и команда rollback получают право записи.

Внешние компоненты, объявленные CMake самого SOAP, обслуживаются его сборкой.
Приложение не содержит отдельных checkout и source pins этих компонентов.
Toolchain и системные требования выбранного SOAP поставляет среда модуля.

## Результаты

`SimulationResult` содержит статус, issues конкретного запроса, final state,
artifacts, request/run ID и provenance. Исходные входы и выходы находятся
в отдельном каталоге каждого запуска. Timeout, отмена или завершение C++
процесса не должны завершать Python-процесс планировщика.

`status` принимает `SUCCESS`, `INPUT_INVALID`, `INFEASIBLE`, `FAILED`,
`TIMEOUT`, `CANCELLED`. `to_dict()` сериализует результат; файлы перечислены
в `artifacts`: input, ephemeris, telemetry, output_info, stdout, stderr,
provenance, result. Их состав зависит от достигнутого этапа исполнения.
Ответ API сохраняет `request_id`; history идентифицирует исполнение через
`run_id`. Нельзя считать отсутствующий файл пустым физическим результатом.

Табличные данные читаются потоком. Неполная сетка, нечисловые значения,
нарушение ориентации или отсутствующая телеметрия сохраняются как ошибка
или неизвестный результат соответствующего измерения. Успешный процесс
сам по себе не подтверждает выполнение команд и физическую допустимость.

Повторяемость проверяется одинаковыми запросами через этот же Python API:
[проверки и результаты](../CERTIFICATION.md). Реальные динамические запуски
выполняются в подготовленной среде; локальные проверки соблюдают
`python3 scripts/local_check.py -- ...` и заданные ограничения ресурсов.
