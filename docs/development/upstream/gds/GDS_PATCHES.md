# Закреплённые патчи GDS и контракт физической модели

Приложению нужен `asc-gds==0.1.0+aps.6`. Это upstream commit
`25fd7cbece5335f95e9acd97daf370b9ba650fb8` из `https://github.com/bullygen/GDS`
с [патчем счётчиков/сборки](../../../../external/patches/gds-search-statistics.patch),
[callback расписания](../../../../external/patches/gds-schedule-validator.patch),
[пригодностью размещения](../../../../external/patches/gds-placement-suitability.patch),
[контекстом полного размещения](../../../../external/patches/gds-duration-context.patch) и
[динамическими весами](../../../../external/patches/gds-network-weights.patch) и
[контекстом условной оценки](../../../../external/patches/gds-network-context.patch).
Пути, ID и SHA-256 шести патчей заданы в
[sources.lock.json](../../../../external/dependency_manifests/sources.lock.json).
Изменения upstream checkout не требуются. Суффикс версии обозначает сборку
этого приложения, а не отдельный опубликованный upstream release.

[Разбор ошибок и ограничений для разработчика GDS](GDS_UPSTREAM_ISSUES.md)
содержит воспроизведения и статус ещё не исправленных случаев.

[Динамические связи по текущему расписанию](DYNAMIC_WEIGHTS.md) описывают
`set_network_weight_provider`, момент обновления W/b и подключение модели
прибора без изменения общего ядра APS.

## Получение и сборка

В build контейнере после установки инструментов из
[инструкции зависимостей](../../../deployment/DEPENDENCIES.md):

```bash
python scripts/dependencies.py sync
python scripts/dependencies.py wheel
python -m pip install --no-index --no-deps --find-links build/wheels asc-gds==0.1.0+aps.6
```

Команда `wheel` проверяет origin, commit и отсутствие tracked edits в
`external/gds`, затем создаёт Git archive. Патч проверяется по SHA-256 и
применяется к сборочной копии в `build/dependencies/gds-<identity>/source`.
`source-receipt.json` фиксирует конфигурацию и hashes полученных исходников.
При продолжении содержимое заново сверяется с Git archive и патчем; одинаковые
файлы сохраняют timestamps, позволяя CMake использовать готовые objects.
Неполный wheel не публикуется.

`build/wheels/receipts.json` относится только к wheels текущей сборки:
имя, SHA-256, upstream commit, версия пакета, hash патча и параметры сборки.
Старым wheels из каталога не приписывается новая source provenance. Манифест
и патч включены также в source distribution приложения. В контейнере этап
builder выполняет эту же команду до установки Python requirements.

Исходный большой `bindings/scheduling.cpp` разделён на четыре блока,
регистрируемые в прежнем порядке: inputs, results, constraints и problem.
Содержимое регистраций сохраняется, кроме нового поля статистики. Меньшие
translation units сокращают пиковую память компилятора. Для bindings GCC/Clang
используется Release `-O1`, для численного ядра — обычный Release `-O3`.
LTO отключён. Число параллельных compiler processes задаётся
`CMAKE_BUILD_PARALLEL_LEVEL`; по умолчанию 1, в Podman builder — `BUILD_JOBS`.
Общий RAM/CPU бюджет сборки задаётся средствами развёртывания.

## Смысл native счётчиков

`Schedule.search_statistics` — доступный для чтения Python словарь,
заполняемый непосредственно C++ функциями `solve_gds` и `min_conflicts`.

| Поле | Что было выполнено |
| --- | --- |
| `solve_gds_calls` | Число вызовов сетевого solver |
| `network_starts` | Число созданных сетей, включая первый запуск каждого solve |
| `network_restarts` | Повторные старты после первого внутри каждого solve |
| `network_steps` | Реально выполненные `net.step()` |
| `network_weight_updates` | Успешные пересчёты мягких связей внутри `solve_gds`; отсутствует при отсутствии provider |
| `min_conflicts_calls` | Все вызовы локального исправления, включая вложенные в solve |
| `repair_steps` | Реально выполненные шаги min-conflicts, суммарно по всем попыткам |

Первый запуск не называется рестартом. Если `options.restarts=8`, но первая
сеть сразу дала корректное решение, результат имеет `network_starts=1` и
`network_restarts=0`. Если исчерпаны три попытки, это три starts и два restarts.
Прежнее поле `iterations` сохранено для исходного API, но из него не выводится
новая статистика. Патч не меняет порядок random draws, nogoods, критерии
выбора, условия остановки и проверки допустимости.

Счётчики добавлены к двум native функциям, используемым APS. Они не заявляют
полную статистику прочих независимых алгоритмов GDS (`genetic`, `gde3`,
`greedy`, `solve_tsp`), которые APS через этот адаптер не вызывает.

## Суммирование в приложении

`plugins/scheduler/statistics.py` измеряет область вызова через `ContextVar`.
Каждое native событие добавляется один раз в каждый охватывающий scope.
Вложенные `plan`/`repair`, перебор калибровок и разгрузок, structural screening
и fallback входят в общий результат, включая отвергнутые варианты. Возврат
выбранного дочернего плана не приводит к повторному сложению его статистики.
Сохраняются суммы, а не растущий журнал всех переходов.

`transition_provider_calls` и `operation_provider_calls` считают реальные
вызовы Python providers, включая компиляцию domains. Это не число физических
перенаведений в конечном расписании и не число сетевых шагов. `model_calls`
и `model_cache_hits` — дельты native cache statistics одной compiled problem,
суммируемые без повторного учёта общего значения cache.

План хранит `diagnostics.gds_counters` для своего публичного вызова.
Benchmark дополнительно измеряет весь метод в `records[].<method>.gds`,
а сводка алгоритма доступна в `metrics.algorithms.<method>.gds_search`.
Там `actual_restarts` соответствует сумме `network_restarts`.
`configured_restart_limits` — отдельная таблица «заданный лимит → число solve
calls», она не подменяет фактические измерения.

Если native вызов прерван исключением, `actual_restarts=null`,
`native_counts_complete=false`; неполные суммы не выдаются за полный расход.
Если компиляция отказала до запуска native solver, число рестартов известно
и равно нулю, однако внутренняя cache statistics может быть недоступна.
В этом случае `model_calls/model_cache_hits=null`, `complete=false`,
но `native_counts_complete=true`. Benchmark требует полноты обязательных
native счётчиков через `complete_gds_diagnostics`; дополнительная cache
диагностика не становится критерием физической допустимости.

После прерывания L1 счётчики возобновлённого сегмента не складываются с
неизвестным расходом прошлого сегмента; `cost_complete=false` блокирует допуск.
Готовый checkpoint использует сохранённые исходные измерения. Для нового
полного сравнения задайте другой `campaign_id`.

## Callback полного расписания в aps.2

`Problem.set_schedule_validator(callback, version)` принимает функцию
`list[Placement] -> list[Violation]`. В callback входят размещения всех
назначенных действий, включая `omitted`; `Placement.action` — индекс исходной
заявки. Не назначенные элементы assignment уже отмечаются native нарушением
`unassigned`. Вызов выполняется при каждой `CompiledProblem.evaluate`, в том
числе во время `min_conflicts` и проверки кандидатов `solve_gds`.
Кэш duration/transition providers не кэширует этот результат.

Callback должен возвращать непустые kind/message, конечную положительную
magnitude, допустимые индексы actions и интервал в слотах либо `(-1,-1)`.
Ошибочный ответ и исключение callback не становятся `feasible=true`.
Версия callback должна быть задана; изменение постановки требует новой compile.
Общее расширение не содержит ни антенной геометрии, ни модели ресурсов КА.
Сценарная логика остаётся в `plugins/scheduler/antenna_visit_rules.py` и подключается через
`plugins/scheduler/antenna_visits.py`; [определения правил](../../../scenarios/antenna/ANTENNA_VISITS.md).

Проверка полного кандидата нужна для правил, которые нельзя выразить попарно
без дополнительных условий: например, максимальный разрыв между соседними
посещениями с optional промежуточным сканом. Порядок заранее не фиксируется.
Участники нарушений используются штатным native repair. Само наличие callback
не гарантирует нахождение допустимого расписания в конечном бюджете поиска.

Новый патч накладывается после патча счётчиков, не меняет чистый `external/gds`
и повышает локальную версию до `0.1.0+aps.2`. APS runtime gate проверяет новый
API и точную версию. Сборка wheel заняла 42,64 s при одном задании компиляции
в cgroup с RAM 1 GiB/swap 0; полная память компилятора отдельным receipt не
измерялась. SHA-256 wheel:
`1b914934db9981f7a55901764e52b982e1ecd61566cfa4ff76fc63c0e67bbdda`.

38 коротких проверок покрыли native callback, repair, границы окна, optional
вставку, правила ICRF-секторов, существующие счётчики, staging зависимостей
и справку. Receipt `build/certification/gds-sequence-2026-10-10.json`:
2,04 s pytest, 2,94 s общий процесс, memory.peak 152879104 bytes
(145,8 MiB), swap/OOM 0. Это установленный GDS wheel и исходники APS;
итоговый независимый wheel всего приложения проверяется отдельно.

## Проверка счётчиков aps.1

Использованы только искусственные задачи из одного-двух действий: ранний
успех, доказанно несовместимые размещения, исчерпание трёх попыток и явное
min-conflicts перед сетевым fallback. Проверены вложенные scopes, исключения,
раздельные callback/cache counts, L1 screening и продолжение готовых caches.
Тестовая сборка/проверки ограничены cgroup 1 GiB, swap=0, 60 s на сегмент;
длительная компиляция продолжалась по сохранённым object files. Реальные
миссии, обучение и native SOAP для этой проверки не запускались.

## Пригодность отдельного размещения в aps.3

`Problem.add_placement_suitability(action_index, callback)` добавляет функцию
`Placement → nonnegative finite double`, вызываемую при компиляции каждого
обычного размещения. Она видит вычисленную duration, start/end, mode/resource.
Значение умножается на существующую пригодность: в domain хранится сумма
логарифмов. Omitted не вызывает callback. Ноль исключает размещение;
неверный action index, отрицательное/неконечное значение и переполнение суммы
логарифмов отклоняются. В APS soft constraints разрешены только значения
в (0, 1], поэтому soft никогда не исключает размещение.

Это отдельный контракт от `Action.suitability`: прежний массив задаёт
пригодность **каждого занятого слота**, которую GDS геометрически усредняет.
Для функции от начала действия усреднение было бы другой задачей.
[Патч](../../../../external/patches/gds-placement-suitability.patch) не меняет прежнюю
семантику и не добавляет антенные/космические модели в GDS. C++ network,
solver и `evaluate` используют уже рассчитанное `Placement.log_suitability`.

APS применяет новый unary API и существующий pair API для
[мягких ограничений](../../../planning/SOFT_CONSTRAINTS.md). Глобальный callback aps.2 и счётчики
aps.1 входят в ту же сборку. Runtime gate проверяет наличие всех четырёх API, включая duration context.
Сборка aps.3 из закреплённого checkout и трёх patches прошла за 43,1 с
при одном compiler job, `memory.peak=566050816` байт, без swap/OOM.
Receipt: `build/certification/gds-preferences-2026-10-10/build.json`.
Это проверка локальной сборки, не приёмка сервера.

## Полный контекст физического callback в aps.4

`Problem.set_duration_context_provider(callback, version)` принимает функцию
`vector<Placement> → vector<double>`. Она вызывается один раз на `evaluate`,
до внешнего schedule validator и физических callbacks. Вход содержит текущие
размещения, включая omitted; unassigned действий в нём нет. Результат должен
содержать только конечные числа. Исключение останавливает evaluate, не выдавая
прежний сертификат.

У `DurationRequest` доступны readonly `context` и `context_version`.
Operation, transition и exact-transition при оценке кандидата получают
одинаковый контекст. Компиляция domains вызывает operation с пустыми context
и version: полного размещения тогда ещё нет. Пустой вектор, возвращённый
provider при evaluate, сохраняет непустую version и не смешивается с compile.
`state` по-прежнему принадлежит одной последовательной линии.

Ключ duration cache включает version, размер и все значения context.
Provider должен кодировать все внешние зависимости детерминированно:
изменение соседнего размещения обязано менять контекст, повтор того же —
воспроизводить его. Счётчик вызовов или скрытая mutable переменная без
изменения ключа не заменяют контекст. Без provider прежние callbacks работают
как раньше. Никаких типов приборов патч не добавляет.

APS передаёт тройки `(goal_index, start_s, duration_s)` всех присутствующих
действий. Плагин КА накладывает бортовые действия на причинный prefix корпуса;
Python replay cache также включает context. Последняя операция проверяет
остаток горизонта. Поэтому изменение downlink не переиспользует проверку
энергии/памяти/ориентации другого размещения.

Воспроизведение: `python scripts/reproduce_gds_issues.py --case duration_context`.
`tests/test_gds_duration_context.py` проверяет все три вида callback, reuse
двух различных результатов, partial assignment, пустой контекст, NaN/Inf и
исключение provider. Задачи содержат два действия и три слота.
