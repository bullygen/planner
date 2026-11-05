# Воспроизведение проверок исследования

Этот документ содержит фактически выполненные проверки. Полные научные
прогоны P1–P8 и приёмка целевого сервера пока не выполнены; их команды и
артефакты будут добавлены после действительного исполнения.

## Локальная среда

Рабочий каталог — корень репозитория. Используется проектный `.venv`,
`scripts/local_check.py`, RAM 1 GiB, swap 0, CPU 1, timeout 60 s.
Проверки выполняются последовательно. Текущие wheel-проверки не запускают
SOAP или обучение. Явные короткие контроли ARIADNA используют закреплённые
каталоги и DE440t; они не являются научной приёмкой.

Исходные W00-команды, состав fixtures и результаты 58 + 23 проверок:
[инвентаризация](2026_10_implementation_inventory.md#выполненная-локальная-проверка).

## W01: установленный wheel

В текущей рабочей копии выполнено:

```bash
python3 scripts/local_check.py -- .venv/bin/python -I \
  build/certification/research-w01/verify-wheel.py
```

Verifier добавляет только изолированный установленный wheel перед
site-packages зависимостей, проверяет bytes изменённых модулей и схему,
запускает выбранные 84 теста с относительными путями, затем проверяет
RECORD и пустой HTTP runtime. Абсолютный путь теста с `[` в имени каталога
pytest интерпретирует как параметризацию; до collection проверяется точный
список выбранных файлов. Параметры конфигурации pytest из проекта отключены.

Результаты, SHA-256, память и границы —
[реестр W01](IMPLEMENTATION_LEDGER.md#w01-проверенный-общий-механизм-паспортов).
Локальный verifier, wheels и receipts находятся в игнорируемом `build/`;
они не поставляются через Git. Это повтор в имеющейся рабочей среде,
**не доказательство воспроизведения из чистого clone**. Тесты и схема входят
в репозиторий, схема и модули — в wheel. Приёмка чистой установки и
production `resource_receipt.json` остаётся открытой частью W07/W12.

API создания, привязки и миграции паспортов описан в
[руководстве](../reference/PARAMETER_REGISTRY.md#python-и-общий-run_task).
Примеры API проверены через настоящие зарегистрированные ScenarioTask,
MSB save/reopen и read-only просмотр на малых сохранённых данных.

## W02/W03: сборка и локальная регрессия

Фактически выполненные команды в текущем checkout:

```bash
python3 scripts/local_check.py -- .venv/bin/python \
  build/certification/research-w02/package-check.py
python3 scripts/local_check.py -- .venv/bin/python \
  build/certification/research-w03/package-check.py
```

Каждый script выполняет последовательные build/install/isolated verification
в одной ограниченной cgroup. Переиспользуется native объект ресурса с
совпадающим hash; исходные научные модели C++ не пересобираются.
W02 проверил 147 контрактов, W03 — 245, включая регрессии прежних слоёв.
Все аргументы pytest относительные и проверяются до collection.
W03 отдельно проверяет JSONL/CAS, отмену, неизвестность и аналитические
балансы; ни настоящая миссия, ни обучение здесь не запускались.

SHA-256 и фактический RSS — в [реестре](IMPLEMENTATION_LEDGER.md).
Scripts и receipts в `build/` локальные, граница чистого clone остаётся
непроверенной. По текущему указанию владельца удалённые подключения не
выполняются; будущие server receipts не подразумеваются этими командами.

## W07: протоколы, сравнение и экспорт

В текущем проектном `.venv` установлен binary wheel `pyarrow==21.0.0`
(optional extra `publication`), остальные зависимости уже присутствовали.
Локальная проверка установленных модулей выполнена командой:

```bash
python3 scripts/local_check.py -- .venv/bin/python \
  build/certification/research-w07/package-check.py
```

Результат: 281 passed из wheel, включая прежние регрессии; точные hashes
и RSS — [реестр W07](IMPLEMENTATION_LEDGER.md#w07-зафиксированные-протоколы-и-сохранённый-анализ).
Тесты `tests/experiment/test_experiment_protocol.py` и `tests/experiment/test_experiment/experiment_export.py`
используют literal records с двумя families и явными отрицательными исходами.
Они проверяют единицы, неизвестности, leakage, пары/CI, MSB save/reopen,
неизменяемость источников, CSV/Parquet/TeX и три графических формата.

Для проверки повторного plotting отдельный Python `-I` запускает экспортный
`plotting.py` в каталоге bundle. Он не импортирует `mission_planner`, а
полученные SVG/PDF/PNG совпадают побайтово с исходными. Это не новая чистая
установка зависимостей и не повтор научного эксперимента. Инструкция для
пользователя bundle — [состав экспорта](../reference/EXPERIMENT_PROTOCOLS.md#состав-экспорта-и-воспроизведение-графиков).

## W05: Single Dish и отдельный контроль native SOAP

В текущей рабочей копии выполнено:

```bash
python3 scripts/local_check.py -- .venv/bin/python \
  build/certification/research-w05/package-check.py
python3 scripts/local_check.py -- .venv/bin/python -I \
  build/certification/research-w05/native-short.py
```

Первая команда проверила 324 контракта установленного wheel; вторая отдельно
вызвала `SoapAdapter.run(SimulatorRequest(... operation="propagate" ...))`
на сохранённом `short_physical/input.json`. Native script до запуска сверяет
состояние READY, hash бинарника, interval=3 s, step=1 s и отсутствие команд.
Тайм-аут native равен 15 s; автообновление выключено. Если локальные assets
или hash не совпадают, script прекращает работу, не устанавливая SOAP.

Контроль получился SUCCESS с сохранённым IGRF warning. Точные время/RSS,
hashes и путь raw outputs — [реестр W05](IMPLEMENTATION_LEDGER.md#w05-физическая-single-dish-модель).
Это контроль выполнения установленного native через актуальный адаптер,
не проверка научной точности SOAP или сквозной миссии P2. Полная модель
радиометра проверена отдельными аналитическими и малым статистическим тестами
с synthetic паспортами; эти два evidence не объединяются в mission acceptance.

## W07: реальные worker cells и replay

Фактически выполнены последовательно из корня checkout:

```bash
python3 scripts/local_check.py -- .venv/bin/python \
  build/certification/research-w07-execution/build-install.py
python3 scripts/local_check.py -- .venv/bin/python -I \
  build/certification/research-w07-execution/verify-contracts.py
python3 scripts/local_check.py -- .venv/bin/python -I \
  build/certification/research-w07-execution/verify-case.py
python3 scripts/local_check.py -- .venv/bin/python -I \
  build/certification/research-w07-execution/verify-replay.py
```

Получены 91 + 8 + 1 passed на одном wheel. Case/replay используют настоящую
малую synthetic antenna модель и scientific inference; SOAP и обучение не
вызываются. Положительный case собирает RunManifest и конечный supervisor
receipt; отрицательный case сохраняет превышение бюджета. Journal replay
в отдельном проекте дал `same_output=true` и не изменил исходный проект.
Hashes, scope измерений и границы — [реестр W07](IMPLEMENTATION_LEDGER.md#w07-реальное-исполнение-ячейки-и-конечный-ресурсный-receipt).

Этот этап продолжен реальным маршрутом ниже.

## Контрольный протокол без научного генератора

[reproduce_tiny_study.py](../../scripts/reproduce_tiny_study.py) проверяет
расписание и публикацию результатов. Пример использует четыре заданных
синтетических скана и метрику `objective:scheduled_time`. L4 выключен,
научные показатели не запрашиваются и не включаются в проверенные scopes.

4 ноября 2026 отдельное окружение `scheduling-venv` создано без
system-site-packages/editable install. Runtime + publication установлен
из локальных wheels под текущим constraints lock. ARIADNA и PyTorch
в этом окружении отсутствуют. Это установка готовых wheels;
чистая пересборка всех C++ зависимостей здесь не заявляется.

**Место выполнения — корень checkout на рабочей машине.** Выполнено:

```bash
python3 scripts/local_check.py -- env -u PYTHONPATH \
  build/certification/ariadna-integration/scheduling-venv/bin/python -I \
  scripts/reproduce_tiny_study.py prepare --data-root build/certification/ariadna-integration/scheduling-study
python3 scripts/local_check.py -- env -u PYTHONPATH \
  build/certification/ariadna-integration/scheduling-venv/bin/python -I \
  scripts/reproduce_tiny_study.py run --index 0 --data-root build/certification/ariadna-integration/scheduling-study
python3 scripts/local_check.py -- env -u PYTHONPATH \
  build/certification/ariadna-integration/scheduling-venv/bin/python -I \
  scripts/reproduce_tiny_study.py run --index 1 --data-root build/certification/ariadna-integration/scheduling-study
python3 scripts/local_check.py -- env -u PYTHONPATH \
  build/certification/ariadna-integration/scheduling-venv/bin/python -I \
  scripts/reproduce_tiny_study.py collect --data-root build/certification/ariadna-integration/scheduling-study
```

Для нового повтора задайте новое имя пустого data-root во всех командах.
Prepare сохраняет два job ID, run возвращает COMPLETE, collect создаёт
`study-result.json` и `publication/`. Существующий проект не перезаписывается.
При ошибке не повышайте local guard: сохраните отрицательный исход и изучите
receipt. Терминальное задание повторно не исполняется.

Получены два VALID и 100 s назначенных наблюдений у каждого метода;
`simulator_calls=0`. Измеренный worker wall time — 15.464 и 15.876 s,
peak RSS — 167784448 и 169312256 B. Это одна synthetic family без CI;
разница времени не доказывает ускорение алгоритма.

Созданы JSON/CSV/Parquet/TeX/SVG/PDF/PNG, проверены 16 hashes и ZIP.
Шесть рисунков повторены побайтово отдельным plotting.py с запрещённым
импортом приложения, без повторного вычисления модели.
Наличие корректного инженерного результата не обозначает scientific или
hardware acceptance. Сведения о пакете и входах — в
`build/certification/ariadna-integration/{wheel-check,scheduling-control}.json`.

## ARIADNA: отдельный научный контроль

Установка необязательного модуля и данные описаны в
[Python API ARIADNA](../development/upstream/ariadna/README.md).
В основном `.venv` выполнены настоящий короткий расчёт полиномов с DE440t,
контроль EOP-производных и mean через полную модель, и условная цепочка
GDS → antenna twin → ARIADNA → GLS. Научная и аппаратная приёмка не заявляются.
Контракты находятся в `tests/astrometry/test_eop_forward.py`, `tests/astrometry/ariadna_cases.py`;
без необязательного модуля или DE440t эти native проверки явно пропускаются.
Ни обычная работа, ни тесты сами не скачивают научные данные.

## W05: солнечные измерения и доставка

В подготовленном checkout, из его корня, короткие контракты запускаются так:

```bash
python3 scripts/local_check.py -- env PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
  PYTHONPATH=src:tests .venv/bin/python -m pytest -c /dev/null \
  --rootdir=. --confcutdir=tests --import-mode=importlib -q \
  tests/instrumentation/test_temporal_measurement.py tests/spacecraft/test_solar_observation.py \
  tests/spacecraft/test_solar_events.py tests/spacecraft/test_packet_observation.py \
  tests/spacecraft/test_payload_resources.py tests/spacecraft/test_delivery_clock.py
```

Аргументы файлов относительные из-за `[` в имени локального каталога.
`-c /dev/null` отключает проектные pytest addopts и расширение collection.
Нужны установленные зависимости проекта и native extension ресурса;
реальный SOAP и его Files/libs этим тестам не нужны. Тесты строят только
синтетические 6-секундные ресурсные/измерительные fixtures.

В текущей среде выполнена также build/install/isolated проверка:

```bash
python3 scripts/local_check.py -- .venv/bin/python \
  build/certification/research-w05-solar/package-check.py
```

Этот служебный verifier находится в игнорируемом `build/`; для нового clone
используйте поставляемые тесты и обычную сборку пакета. Результат — 287
выбранных проверок из установленного wheel, а не независимые 287 новых
научных экспериментов. Hash, RSS, состав моделей и оставшийся объём указаны
в [реестре](IMPLEMENTATION_LEDGER.md).
