# Python-коннектор SOAP

## Устройство

`SoapSimulator` запускает release-console SOAP как отдельную Linux process
group с `shell=False`, закрытым stdin и относительным именем `input.json` из
каталога запуска. Timeout, отмена, `exit()` или сигнал в C++ не завершают
Python-процесс. Маркер `NO PLAN FOR COMBINING 3 REACTION WHEELS` завершает всю
группу сразу и возвращает `INFEASIBLE`.

Код адаптера находится в `src/mission_planner/plugins/twin/soap_adapter`, как в §28 PDF.
Изменяемая установка вынесена в `$MISSION_PLANNER_DATA/system/simulators/soap`
(локально `data/system/simulators/soap`, в контейнере `/data/system/simulators/soap`).
`MISSION_PLANNER_SOAP_ROOT` или аргумент `root` позволяют явно указать другой
корень установки. В нём находятся единственные копии `Files` и `libs`. Активный
upstream source расположен в `source`, release-console — в `build/soap`, а
единственная предыдущая сертифицированная установка — в `previous`. Upstream
`source/Files` и `source/libs` являются ссылками на локальные полные наборы,
поэтому EGM2008, EGM96, de440, CSPICE и SOFA не дублируются.

## Установка и обновление

На Ubuntu один раз установите toolchain:

```bash
# Toolchain устанавливается внутри setup/build контейнера.
bash scripts/install_soap_build_dependencies.sh
python tutorials/soap/01_status_and_install.py
```

Основной воспроизводимый способ установки описан в
[`external/README.md`](../../../../../external/README.md): `external/dependency_manifests/sources.lock.json` фиксирует SOAP,
GDS и SRP; `scripts/dependencies.py soap` собирает и сертифицирует exact checkout.
По умолчанию `SoapSimulator()` работает offline и не устанавливает отсутствующую
версию автоматически. `auto_update=True` ниже — отдельный явно запрошенный
механизм проверки upstream releases, не используемый серверным startup.

При первом `SoapSimulator(auto_update=True)` GitHub API проверяется только на
stable semantic Releases: draft и prerelease исключены, ветка `master` и
отдельный список tags не используются. Exact tag commit проверяется после
clone; commit зависимости SRP разрешается и фиксируется отдельно. Затем CMake
собирает CPU console и в staging выполняются:

1. нулевой native parse-smoke;
2. отрицательная проверка обязательного `#1110_interval` при exit code 0;
3. короткая физическая модель с проверкой трёх выходов;
4. границы действий, скорость сканирования, hold–slew–hold, сетка орбиты,
   импульс/топливо и инерция маховиков;
5. проверка exact upstream `test.json`, повторяемости и console/adapter на
   двух коротких certified fixtures.

У текущего upstream reference есть известные ошибки входных данных;
его ожидаемый отказ не считается успешной validation. Условия активации,
точные критерии сравнения и расположение отчётов — в
[приёмке сборки](../CERTIFICATION.md).

Только после них active заменяется атомарно. Ошибка сети, CMake или сертификата
оставляет прежнюю установку и состояние `READY_WITH_UPDATE_ERROR`. Если уже
использованный stable tag указывает на другой commit, состояние становится
`RELEASE_TAG_CHANGED`; автоматической подмены нет. `rollback()` меняет active и
previous местами. Человеко-читаемый `status.json` создаётся автоматически —
ручного редактирования этого файла не требуется.

## API

Проверка перехода приложением описана в
[TRANSITIONS.md](../../../../scenarios/spacecraft/TRANSITIONS.md): полный L2
вызывает `SoapTwin`, а отдельная низкоуровневая проба quaternion не проверяет
ресурсы. Короткая проба ограничивает конец propagate и может использовать
проверяемый файловый cache, сохраняя исходную эпоху и начальное состояние.

Приложение, L3 twin и учебный preflight используют единый вход PDF §10.2:

```python
from mission_planner.ports.simulator import SimulatorRequest
from mission_planner.plugins.twin.soap_adapter import SoapAdapter, SoapSimulator

adapter = SoapAdapter(SoapSimulator(auto_update=False))
adapter.ensure_ready()
capabilities = adapter.capabilities()
result = adapter.run(SimulatorRequest(
    simulator="soap", operation="propagate", payload=payload,
    options={"timeout_seconds": 120.0},
))
```

Равнозначный JSON запрос содержит **все шесть** полей:

```json
{
  "contract_version": "1.0",
  "request_id": "идентификатор-запроса",
  "simulator": "soap",
  "operation": "propagate",
  "payload": {},
  "options": {"timeout_seconds": 120.0}
}
```

`payload` в примере — место для полного физического SOAP JSON из
[PAYLOAD.md](PAYLOAD.md). Общий `SimulatorRequest` проверяет только envelope и
конечные JSON данные, не содержит отдельной схемы аппарата. Python-конструктор
может создать `request_id` автоматически; JSON-вход требует явного ID.
Пути внешних данных в JSON разрешаются относительно рабочего каталога процесса
адаптера; для собственных файлов указывайте абсолютные пути внутри серверного
контейнера. Путь исходного JSON-файла не передаётся как скрытый контекст запроса.

| Операция | Options | Исполнение |
| --- | --- | --- |
| `validate` | `native`: boolean, по умолчанию `true` | Существующая native validation; при `false` только структурная проверка payload |
| `propagate` | `timeout_seconds`: положительное конечное число, по умолчанию 300; необязательный `actions` | Без `actions` исполняются `attitude_modes` исходного payload. Явный список полностью заменяет эти режимы, включая пустой список |

Команды `actions` имеют поля `kind`, `start_s`, `duration_s`, `parameters` и
используют прежнюю физическую компиляцию `SoapAction`: `stop`/`dump` имеют
пустые parameters, `scan` — `velocity`, `slew` — `quaternion` в порядке w,x,y,z.
Параметры секунд/радиан остаются в SOAP-плагине. Неизвестные версии, операции,
simulator ID и options отклоняются до вызова backend. JSON не содержит
исполняемых callback: cooperative cancellation передаётся отдельно через
`adapter.run(request, cancelled=...)`.

Ответ — `SimulationResult` с прежними status/issues/final_state/artifacts и
`request_id` вызывающего кода. ID запроса отличается от `run_id` физического
исполнения: cache может вернуть тот же native run другому запросу. Backend
history остаётся паспортом физического вызова; envelope ID сохраняется в
ответе и provenance L3/учебной validation. Старый результат cache не меняется.

`capabilities()` объявляет `validate`, `propagate`, cancellation и prefix
replay. `stateful=false`, `checkpoint_restore=false`; session/transition
операции через envelope пока не поддержаны. L2 oracle использует `propagate`
для явной сетки длительностей с replay prefix. Это не точный непрерывный
минимум slew и не сохранённое состояние native процесса.

`SoapSimulator` обслуживает lifecycle, native runner и историю внутри
SOAP-плагина. Его служебная поверхность для сопровождения адаптера:

```python
from mission_planner.plugins.twin.soap_adapter import SoapAction, SoapSimulator

soap = SoapSimulator(auto_update=False)  # использовать уже установленный active
soap.ensure_ready()                      # offline, если active готов
soap.status()
soap.validate(payload, native=True)
soap.run(payload, timeout_seconds=120)
soap.run_action(payload, SoapAction.stop(0, 3))
soap.run_sequence(payload, [
    SoapAction.stop(0, 1),
    SoapAction.scan(2, 2, (0, 0, 0.001)),
])
soap.list_runs()
soap.rerun(run_id)
soap.rollback()
```

Для cooperative cancellation передайте в `validate`, `run`, `run_action`,
`run_sequence` или `rerun` callback `cancelled=lambda: event.is_set()`. После `True`
завершается вся process group и возвращается `CANCELLED`.

Фабрики `SoapAction.stop`, `scan`, `slew`, `dump` используют секунды от
`simulation.start_time`. Для scan нужен трёхмерный velocity, для slew —
нормированный quaternion в порядке `w,x,y,z`.

Каждый native-вызов получает новый `history/<run-id>` с точным переданным
`input.json`, stdout/stderr, всеми физическими файлами и компактным
`result.json`. `rerun` создаёт дочерний run с `parent_run_id`, исходный каталог
не меняется. Автоматического retention нет.

`result.json` хранит `execution_mode` (`run`, `native_validation` или
`structural_validation`) и `input_sha256`. Повтор проверяет ID/hash входа
и сохраняет режим, в том числе при повторном `rerun`. Структурная проверка
не вызывает native executable. Запись без mode/hash требует исходного
запроса: режим не угадывается по названию предыдущей операции.
`uncompiled_actions` означает, что последовательность не прошла компиляцию
в SOAP payload; её нужно передать заново через `run_action/run_sequence`.
Запуск одного base JSON вместо отклонённых actions запрещён.

Новый run фиксирует текущие версии SOAP и файлов; для численного
воспроизведения восстановите версии исходного паспорта. Это отличается от
обычного повтора input на обновлённой установке. Параллельные вызовы получают
разные каталоги, даже при совпадающих исходных output paths.

## Статусы результата

| Статус | Значение |
|---|---|
| `SUCCESS` | нет fatal diagnostics, все файлы корректны и горизонт покрыт |
| `INPUT_INVALID` | payload отклонён структурно или native parser |
| `INFEASIBLE` | физически/алгоритмически невозможный план, включая код 21 |
| `FAILED` | runtime, output или неизвестная fatal ошибка |
| `TIMEOUT` | превышен timeout, process group завершена |
| `CANCELLED` | вызов отменён, process group завершена |

`SimulationResult` содержит release/commit, final state из последней доступной
корректной строки ephemeris, пути артефактов и полный список `SimulationIssue`.
Состояние сохраняется и при неуспехе: наличие `final_state` не заменяет
проверку `ok/status` и покрытия горизонта.

`artifacts.action_outcomes` указывает на `action_outcomes.json`
(`soap-action-outcomes-1.0`), структурированный разбор `output_info.txt`.
Каждая строка содержит время, режим, `isObserved`, входную `duration_s`,
выходную `sd_time_s`, вектор `momentum_nms` и `fuel_raw`. Parser сохраняет
исходный FUEL без назначения единицы по названию; интерпретация требует
паспорта native сборки. Таблица с `FLAG=0` даёт `INFEASIBLE` и
`SOAP_ACTION_NOT_OBSERVED`; `FLAG=1` не является научной приёмкой L3.
Пустая таблица сохраняется как пустой список. Неизвестные колонки, неверные
флаги/числа и повреждённые строки дают `SIMULATOR_ARTIFACT_INVALID`;
raw файл остаётся в истории, структурированный результат не выдумывается.
Полный исполняемый
каталог native-сообщений: [`STATUS_CODES.md`](../../../../../src/mission_planner/plugins/twin/soap_adapter/STATUS_CODES.md).

Каждый вызов native runner также сохраняет `run-provenance.json`
(`artifacts.provenance`). Он содержит SHA-256 фактического `input.json`,
версию и hashes адаптера/parser, upstream, фактически выбранный executable,
hashes внешних файлов из подготовленного входа. Для орбиты и пользовательских
файлов вне установки действует та же проверка. Снимки `before` и `after`
сравниваются; изменение возвращает `PROVENANCE_INPUT_CHANGED` и неуспех.
Отсутствующие файлы и версии записываются как `null`.
Это паспорт входов, а не самостоятельное подтверждение физической точности.

Учебная стадия сохраняет input/result/provenance в CAS проекта независимо от
отбора raw файлов; см. [L3/L4 и воспроизводимость](../../../../scenarios/training/EVALUATION.md).

Чтение ephemeris/telemetry выполняется построчно. Проверка артефактов сохраняет
только крайние отсчёты, проверяя также все промежуточные строки; `SoapTwin`
собирает телеметрию без промежуточной копии полной таблицы.
`parse_table` для численного анализа по-прежнему материализует результат.
Состав L3, ошибки и границы памяти описаны в
[инструкции полного прогноза](../../../../scenarios/spacecraft/ROLLOUT.md).

Детали JSON и последовательностей: [`PAYLOAD.md`](PAYLOAD.md). Диагностика:
[`TROUBLESHOOTING.md`](TROUBLESHOOTING.md).
