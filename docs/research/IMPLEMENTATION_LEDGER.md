# Реестр выполнения полного ТЗ

Контракт: [TZ_FULL.md](../TZ_FULL.md). Исходная ревизия:
`2cc89dc49e55a4107ec33eb424588a900f6108de`.
[Инвентаризация](2026_10_implementation_inventory.md) содержит реальные пути,
входы/выходы, тесты и границы доказательств.

| Работа | Состояние новой поставки | Доказательство / остаток |
| --- | --- | --- |
| W00 | Выполняется | Матрица P1–P8 создана до изменения кода; 81 малый контрактный тест прошёл; introspection 18 engines/30 tasks; обязательное чтение и полная ревизия ещё не закончены |
| W01 | Частично реализована и проверена | Реестр, семь пресетов, источники/единицы/диапазоны, MSB migration и L3 preflight; осталось полное покрытие приборов/станций и научных входов |
| W02 | Программный контракт проверен, native evidence открыт | JSON/API/MSB, причинный replay, model/Files/libs cache, статусы unknown, duration→repair и fresh full rollout; 147 проверок wheel |
| W03 | Ресурсный контур реализован и проверен локально | Общий streaming protocol, CAS-потоки, балансы/невязки, crossing событий, паспортная АКБ; полный native/L4 поток и калибровка моделей остаются отдельными работами |
| W04 | Частично реализована | Число/длительность/паузы сканов КРСДБ, выбор сети, контакты и общий L1; остальные структурные решения, multi-fidelity и baseline matrix открыты |
| W05 | Научные каналы частично реализованы и проверены локально | Радиометр/GLS, каталог получателя/AoI, solar observer/evaluator, несколько L4 каналов, композиция объектов; ПВЗ использует полную внешнюю ARIADNA, различает data/posterior rank и sampling error. Приёмка P1–P5 ещё открыта; receipts по этапам ниже |
| W06 | Не завершена | Страты/интервалы, repair, sensitivity, ranking reversals |
| W07 | Общий путь подтверждён в чистом runtime окружении | Два реальных worker jobs, fixed budgets, RunManifest/receipt, все export formats и standalone plotting; большие batches и научные P1–P8 матрицы ещё открыты |
| W08 | Не завершена | Verified data producer, conditional transformer, GPU/OOD checks |
| W09 | Не завершена | Open decision model adaptation и сравнения |
| W10 | Не завершена | Geometry/SRP inverse design и native roundtrip |
| W11 | Не завершена | Оформление без названия ПО проверено: 66 контрактов и Firefox с реальным HTTP; [отчёт](../ux/IMPLEMENTATION_REPORT.md). Уточнения владельца: [общие модули, календарное редактирование, категории действий и измерение путей P1–P8](../ux/SCENARIO_WORKSPACE.md); реализация и приёмка открыты |
| W12 | Локальная работа по указанию владельца | Сеть/сервер недоступны, подключение не повторяется; требуется локальный resource receipt, серверная/GPU приёмка не заявляется |

| Направление | experiment_executable по новому ТЗ | research_conclusion_supported | manuscript_ready | hardware_certified |
| --- | --- | --- | --- | --- |
| P1 КРСДБ imaging | Короткие GDS/SOAP/ARIADNA/image цепочки и варианты числа сканов проверены; полная матрица исследования открыта | Не доказано | Не доказано | Не заявляется |
| P2 Single Dish | Не доказано | Не доказано | Не доказано | Не заявляется |
| P3 ПВЗ | Проверены ARIADNA, полный covariance/GLS и короткая связка с L2/L3; полная научная серия не доказана | Не доказано | Не доказано | Не заявляется |
| P4 Солнце | Два независимых ресурсных→L4 пути main/ОАИМ проверены; физическая/native миссия не доказана | Не доказано | Не доказано | Не заявляется |
| P5 Группировка | Есть независимые состояния, координация контактов и общий каталог получателя; полная маршрутизация и научный сценарий открыты | Не доказано | Не доказано | Не заявляется |
| P6 Transformer | Не доказано | Не доказано | Не доказано | Не заявляется |
| P7 Decision model | Нет сквозного маршрута | Не доказано | Не доказано | Не заявляется |
| P8 Экран | Нет сквозного маршрута | Не доказано | Не доказано | Не заявляется |

Ни один открытый пункт не снимается числом unit tests, наличием модуля,
сохранённой конфигурацией или старым receipt. Коммит всей выполненной задачи
предусмотрен пользовательским запросом; этот реестр не заменяет реализацию.

## Код установки отделён от данных

Установленный SOAP перенесён в `external/spacecraft/soap_runtime`.
`data/system/simulators/soap` содержит `Files` и `history`; source/build/libs,
предыдущая версия и status находятся с установленным кодом. Python API,
cache/provenance, установщики и контейнерные volumes используют отдельные
пути к установке и I/O. Установка внутри каталога данных отклоняется.

При переносе побайтово сверены 7780 файлов входов/истории, 4795160682 байта;
содержимое не изменилось. У трёх научных файлов снят ненужный execute bit.
Аудит всего `data` не нашёл исходников, библиотек или ELF; запускаемых файлов
также нет. После переноса native certification прошла, установка `READY`.
248 выбранных контрактов адаптера, lifecycle, provenance, установки и rollback
пройдены. Дополнительно из установленного wheel прошли 172 теста, HTTP,
проверка 470 файлов приложения и 26 файлов SoapAdapter 0.2.0, а также
реальный GDS → SOAP → ARIADNA/image контроль. Старый native run успешно
повторён после переноса без изменения оригинальной истории.
Артефакты: `build/certification/runtime-layout/`.
Wheel SHA-256: `9ab168370792ec98117c8d9ffadd3a950e04ebb6f091a9b2c64d1b9677cbd55c`.

`build` очищен от старых установленных копий, повторных HTML-сборок,
временных venv, bytecode и сборочных логов: около 4.4 GiB → 1.4 GiB.
Сохранены wheels, текущая проверенная сборка и уникальные исследовательские
данные/рисунки/receipts. Перечень удаления — `build/cleanup-manifest.json`.

## Сценарии в исходниках и документации

Корневой пакет `scenarios` удалён. Пять исходных постановок побайтово
сохранены в `docs/sources/requirements/` с исключением из Git. Инструкции
запуска объединены с `docs/scenarios/*/README.md`; композиция экспериментов
остаётся в `src/mission_planner/scenarios/`. Запуск выполняется через
`mission-planner scenario <имя>` и общий `app.scenario_runner`.

В установленном wheel прошли 67 выбранных тестов CLI, workflow, контрактов,
антенного отчёта и контейнерной поставки; проверены 457 файлов приложения,
HTTP и 612 страниц справки. Wheel не содержит корневого пакета `scenarios`.
Из отдельной рабочей папки новая CLI создала реальное задание worker/GDS:
один антенный скан, FEASIBLE, 25 s наблюдений, 75 station-s, без нарушений
и вызовов научной модели. Артефакты: `build/certification/scenario-layout/`.
Wheel SHA-256: `8e1ad553cd8221c3debb4d8658f601cf806300fc5dadf580c35ae1c3ab227a82`.

Расширенный прогон дал 88 passed / 7 failed. Семь проверок в
`tests/test_svlbi_calibration.py` требуют обновления тестовых входов под явно
выбираемый L4: шесть не задают `science.bands`, ещё одна вызывает миссионный
observer с отключённым профилем. Они не включены в успешно пройденные 67
проверок и не считаются подтверждением научного маршрута.

## Число сканов как параметр внешнего поиска

`svlbi_scan_count` выбирает целочисленный начальный фрагмент явно заданного
пула batch. Согласованно меняются SCI/service/calibration, штатные связи
порядка и состав goal_ids окон сеанса. Пользовательские правила, critical,
locked/past и другие связанные процедуры не удаляются; несовместимый
диапазон отклоняется. Длительность и gap сочетаются с count независимо
от порядка переменных. При одном скане gap записывается как `INACTIVE`
с причиной. Начальное приближение требует повторной проверки.

Общий codec поддерживает завершающий этап структурных изменений и записи
применимости параметров. Идентичность кандидата вычисляется из фактического
входа после округления и преобразований: одинаковые целые количества и
неактивные значения переиспользуют кэш. Малый внешний поиск с настоящим GDS
сохраняет недопустимые количества отдельно и не выдаёт им научные objectives.

Реальные короткие GDS → SOAP → ARIADNA/image контроли для 1/3 сканов дали
10/30 s наблюдений, 2/6 visibility samples, без нарушений. Выполнено
16 native-вызовов суммарно. Качество изображения сохранено как рассчитано;
увеличение числа сканов не выдаётся за гарантированное улучшение.
Это синтетические контроли цепочки, не статистическая исследовательская серия.

Из установленного wheel пройдены 127 тестов, HTTP, реальный worker подготовки
задачи и повторные GDS/SOAP/ARIADNA проверки 1/3 сканов. Проверены 470 файлов
RECORD приложения, 1813 записей справки и 620 страниц документации.
Wheel SHA-256: `58b830e6e6eac847e89ba67495b775b685f409da9a462712aa869adc448e1560`.

Тесты: `tests/test_svlbi_count.py`, `tests/test_svlbi_timing.py`;
артефакты — `build/certification/svlbi-count/`. Открыты остальные переменные
состава/полос/политик и полная параметризация научных исследований.

## Общий сценарный запускатель

`ApplicationPlugin.scenario_workflows` и `ScenarioWorkflow` определяют тип
входа, подготовку последовательности операций и необязательные CLI hooks.
В `app/scenario_runner.py` нет ветки обучения или выбора конкретного
сценарного типа. Подготовка проверяется до создания проекта/задания;
последующие шаги получают предыдущий результат и используют уже объявленную
worker/trainer роль. Обучение объявляет `dataset → train` в сценарном модуле,
сохраняет явный бюджет и не регистрирует модель автоматически.
Стандартный учебный пример использует `scheduled_time`, science выключена.

Проверены неизвестный прибор с входом DataProduct, импорт JSON, сохранение
receipts, ошибочные декларации без побочных записей, прежний
`--training-config` и очереди. Из установленного wheel прошли 112 тестов,
469 файлов RECORD, 24 движка и HTTP. Реальный CLI → worker → GDS/антенны
контроль: `FEASIBLE`, scheduled_time=25 s, station_time=75 s, 1 цель,
нет нарушений. Научный генератор, SOAP и обучение не запускались.

Артефакты: `build/certification/scenario-workflows/{wheel-check,cli-control}.json`.
Worker job: `63b06236ce4c4f4fa716b104614a3e28`; wheel SHA-256:
`4720ffe1c7fc8d867464e9718e7a22848072099aa2d3ae12e07f52f1b8214cc1`.
Общий маршрут не заменяет оставшиеся W04–W11 и исследовательские серии P1–P8.

## Доменная структура и проверка установленной поставки

Код сгруппирован по [предметным доменам](../development/ARCHITECTURE.md)
внутри уровней plugins, physics и scenarios; общие протоколы исследования
находятся в `plugins/experiment`. Тесты и tutorials следуют тем же границам.
Композиции КРСДБ и общие сценарные модули остаются на родительском уровне.
SOAP и самостоятельный Python-адаптер расположены рядом в
`external/spacecraft`; `external/python` не используется. Native resource core
импортируется из `mission_planner.plugins.twin.spacecraft._resource_core`.

Проверка от 5 ноября 2026: 154 выбранных теста из установленного wheel,
464 файла RECORD приложения, 24 файла SoapAdapter, 24 движка,
1793 записи конфигурационной справки, HTTP и 614 страниц документации.
Отдельно пройдены 99 проверок экспериментальных протоколов, орбитального
времени, ARIADNA ПВЗ и ресурсных контрактов. Проверки UI extensions,
антенных графиков, downlink и training dashboard пройдены.
Реальный короткий GDS → SOAP → баланс остаётся `FEASIBLE`; SOAP повторно
сертифицирован после переноса checkout. Файлы Python из wheel побайтово
сверены с исходниками; старых файлов перемещённых модулей в wheel нет.

Wheel SHA-256: `db98eeb37c9ceea7de7c5692c4fd076905e830583d30af06d7fae7a4a0315ffa`.
Артефакты — `build/domain-refactor/`: `wheel-check.json`,
`installed-contracts.xml`, `planner-control.json`, `soap-certification.log`,
`import-audit.json`, `cleanup.json`. Три внешних checkout чистые и соответствуют
source lock. Полная исследовательская и production приёмка не выполнена.

## ARIADNA: наземные и космические базы

Общая подготовка CFX/EOP находится в `plugins/science/astrometry/ariadna_cfx.py`.
Наземный маршрут сохраняет полную ARIADNA и центральные производные xp/yp/UT1
для GLS. `plugins/science/spacecraft/ariadna_orbit.py` передаёт отсчёты L3
в тот же API для КРСДБ; UVW и delay используются в visibility/image и
geometry/beam. Локальная проекция орбита–станция заменена внешними полиномами.
Научная часть остаётся явно подключаемой.

Проверены реальный SOAP → ARIADNA на трёх базах и малый сквозной
GDS → SOAP → ARIADNA → visibility → image. Последний дал `FEASIBLE`,
2 измерения, ранг Fisher 4 при 9 пикселях и `identifiable=false`.
Это синтетический контроль маршрута, не приёмка изображения или миссии.
80 проверок КРСДБ прошли, включая masks обслуживания/калибровки и станции,
отдельный geometry-only, MSB roundtrip и графики. Наземные EOP/GLS проверки
с полным native API также пройдены.

Хеши JPL/EOP/станционных каталогов входят в L1 cache и checkpoint через
общий `ApplicationPlugin.evaluation_inputs`. Замена файла по тому же пути
инвалидирует оценку; изменение входов во время вычисления запрещает запись
в кэш. Профиль без science не открывает эти входы. Проверки —
`tests/astrometry/test_ariadna_input_identity.py`.

Установленный wheel проверен отдельно через `python -I`: 130 выбранных тестов,
467 файлов RECORD приложения, 24 файла SoapAdapter, 1812 записей справки
конфигурации, 24 движка и HTTP. Source parity подтверждена; реальный
GDS/SOAP/ARIADNA/image контроль запущен из установленного пакета.
Wheel SHA-256: `a49e4f01e6770f160d35411e875698a285262bb1667a69203f3096e4830f95b7`.

Receipts — `build/certification/ariadna-svlbi/{space-control,planner-control}.json`.
Полные миссии P1/P3, многооконные серии, научные сравнения и серверная приёмка
остаются открытой частью основного ТЗ.

## Внешние Python API: текущая поставка

GDS — `asc-gds==0.2.0`, API 2, commit
`7841700dd96c18b2e03ce7fabc1948ce13c3e7e5`. Планировщик использует
публичные callbacks, `EmptyDomainError`, `RunDiagnostics` и capability table.
Wheel собран штатным backend из чистого checkout; его SHA-256:
`6b1aeb1ad4aae25808166ca556f88683aec15465ac56748ed67e66062a44b83a`.

SOAP подключается через самостоятельный пакет `asc-soap-adapter==0.2.0`
(import `soap_adapter`), без зависимости от планировщика. L3-коннектор
преобразует общий request/result и подключает бюджет native-вызовов.
Установка из `soap_development` принадлежит адаптеру; CLI передаёт ему
source/asset manifests и runtime root. Runtime имеет
`source_policy=adapter-managed`, hashes фактических исходников, рецепта,
бинарного файла и входов. У CMake модуля собственные зависимости; отдельных
checkout этих компонентов в планировщике нет.

Проверено 5 ноября 2026 под guard 1 GiB / 60 s:

- 235 контрактов SOAP, lifecycle, установки, cache, переходов и границ plugins;
- 66 проверок самостоятельного API, орбитального ввода, provenance, времени,
  бюджета вызовов и container installer;
- реальные native проверки parser, сеток времени, scan, slew, полного тензора
  маховиков и восьми вариантов расхода топлива/импульса; установка `READY`;
- установленный внешний API при запрещённых импортах `mission_planner`:
  validate, propagate 3 s, history и replay; все отсчёты повторного расчёта
  совпали точно (4 строки эфемерид, 3 строки телеметрии);
- короткий расчёт GDS → SOAP → ресурсный баланс: `FEASIBLE`, без нарушений,
  scheduled_time=3 s, science выключена.

Артефакты: `build/certification/soap-package/{certify.log,standalone-control.json}`,
`build/certification/soap-upstream-api/planner-control.json` и
`external/spacecraft/soap_runtime/build/certification/`. Это ограниченная локальная
проверка реализации; полные миссии P1/P2/P4 и production приёмка остаются открыты.
Научные тесты явно включают полный ARIADNA API.

Проверено локально 4 ноября 2026:

- 85 контрактов публичного GDS API из установленного wheel;
- 116 проверок SoapAdapter, установки и container installer, 19 проверок
  повторяемости на малых заданных данных;
- 155 проверок нового установленного wheel планировщика, включая настоящую
  ARIADNA, критерии расписания, изоляцию процессов и контракт единиц;
- 456 файлов RECORD, 24 движка, HTTP и страницы справки сверены с поставкой;
- 590 страниц справки прошли проверку ссылок;
- 23 проверки экспериментов и пакетного генератора прошли отдельно.

Стандартные примеры антенн, КА и КРСДБ имеют пустые observation/science.
Метрики расписания подключаются через `ApplicationPlugin.planning_metric_providers`.
Проверен малый NSGA поиск состава антенной сети по инженерным критериям.
В отдельном свежем venv без ARIADNA и PyTorch выполнены два реальных worker:
оба VALID, `scheduled_time=100 s`, `simulator_calls=0`, только scopes
`structural`/`model_feasible`. Все семь форматов публикации созданы;
16 hashes и ZIP проверены, шесть рисунков воспроизведены побайтово
самостоятельным plotting.py без импорта приложения. Одна family не даёт CI
или научного вывода.

Полный внешний Python-модуль ARIADNA собран из commit
`1eb9cb7688c433254627fb32331122c5ac2b3c6a`. Linux упаковка не меняет его
вычислительные исходники. SHA-256 wheel: `212631b9c33dc0879dd8ea9986fd12a0407c66129a636690d3c9bf8186ef01f8`.
На настоящем DE440t получены полиномы наземных станций и космической
станции по upstream SCF, а также delay/uvw баз в двух 12-секундных контролях. В EOP генераторе номинал, обе стороны производных
и mean при истинном EOP вычисляет ARIADNA. Самостоятельные функции задержки
удалены. Пройдена также короткая цепочка GDS → antenna twin → ARIADNA → GLS
на восьми сканах. Это условная проверка модели и интерфейса, не приёмка P3.

Все вычислительные проверки выполнены через local guard. Физический SOAP
и обучение здесь не запускались. Новая установка C++ SOAP, самостоятельная
упаковка модулей двойников, полный SVLBI/UVW путь ARIADNA, перенос научных
пресетов/обучения на явные входы модели и научная приёмка остаются открытыми.
Текущий EOP интерфейс ограничен тремя календарными датами и не вводит
ненулевые clock/ZWD truth offsets. Полные P1–P8 и W00–W12 не закрыты.

Текущий wheel приложения: `13994394dcce2aee9eb9421bf502c6f983e7510e02c2884ffd5c870a79da5935`;
source tree: `0dcea94abf02500e42f3d71f9f9f432c2759b4c3f0ad88ddb2b87fd14fdd40c3`. Свидетельства:
`build/certification/ariadna-integration/{wheel-check,scheduling-control}.json`,
`build/certification/ariadna-integration/scheduling-study/study-result.json`,
`build/certification/ariadna-api/native-control.json`,
`build/certification/gds-0.2.0/installed-api.xml`,
`build/certification/soap-python-api/{contracts,repeatability}.xml`.

## W01: проверенный общий механизм паспортов

Переиспользованы `DataProduct`, `ScenarioTask`, `run_task`, converter единиц
и версионируемое сохранение результатов. Нового класса MSB, HTTP route или
очереди не добавлено. Пресеты относятся к `scenarios`, ранняя проверка перед
SOAP/ресурсами — к L3, общий контракт — к файлу плагинов.

Изменения:

- `plugins/parameters.py` и `plugins/parameter-registry-1.0.schema.json`:
  `ParameterRecord` / `ParameterRegistry`, immutable коллекции, finite/units,
  coverage, source records, диапазоны/дискретные значения, hash и отказ на конфликт.
- `scenarios/spacecraft/navigator_profiles.py`: generic, SM, Arka, Spectr-R, Spectr-RG,
  heritage и synthetic presets. Неизвестные характеристики не заполнены
  средними/нулями; модельные SSD/БРТК не выданы за flight heritage.
- `scenarios/parameter_passports.py` / `scenarios/builtin.py`: создание,
  привязка, сохранение прежних настроек и read-only просмотр. Старый intent
  и его численные поля сохраняются; результат — отдельная версия.
- `plugins/twin/spacecraft/spacecraft_passport.py`, `soap_twin.py`,
  `spacecraft_resources.py`: повторная сверка до native или ресурсного
  расчёта; новый код и схема включены в engine identity.
- `pyproject.toml`: схема включена в wheel. API и первичные источники —
  [паспорта параметров](../reference/PARAMETER_REGISTRY.md).

Числа сверены по странице «Миллиметрона», материалу пресс-службы РАН,
официальной странице НПО Лавочкина в поисковом индексе (прямой HTTP timeout)
и существующему ресурсному контракту. Ссылки/даты/границы подтверждения
сохраняются в записях и руководстве.

Выполнены **84 проверки установленного wheel**: новые паспорта, архитектурные
контракты, thermal preflight и выбранные шестисекундные ресурсные примеры.
Pytest **6.95 s**, verifier **9.990 s**, guard **11.089 s**, пик RSS процесса
**264581120 B**, swap peak **0 B**. Runtime проверил **413 файлов RECORD**,
18 движков и HTTP на временном пустом проекте; научных jobs **0**. Все
импорты APS и выбранные source bytes сверены с wheel.

Артефакты в игнорируемом `build/certification/research-w01/`:
`installed-passports.xml`, `wheel-check.json`, `wheel-check.log`, `build.log`,
`install.log`. SHA-256 wheel:
`5392b270e32ed775c844deb450892db878d42e204446a0f93ae72d7c2bf50c19`.
Source tree SHA-256:
`c92aa8435ee3c346d939bf2fbd88e11364bf47a93d30e8e2f5a374566de1a909`.
Сборка отмечена `git_dirty=true`; базовый HEAD не выдаётся за коммит новой
реализации. Native extension переиспользован с совпадающим SHA-256.

Первый verifier ошибся при сборе тестов: pytest разобрал `[` в абсолютном
пути как начало параметризации, выбрав родительский каталог. Сбор завершился
с ошибками, тестовые функции не выполнялись. Прогон не включён в успешные 84;
журнал и JUnit сохранены как `*.collection-error.*`. Причина подтверждена
чтением `_pytest/main.py::resolve_collection_argument`. Исправленный verifier
передаёт относительные имена, отключает autoload сторонних pytest plugins и
проверяет точный список файлов в `pytest_sessionstart` до collection.

Осталось: паспорта всех приборных/станционных величин, миграция их предметных
bindings, перенос паспортов в научные протоколы. В W03 прежний программный
предел 70 Ah отделён от новых явно паспортизованных конфигураций. UI W11 ещё не пройден;
scientific/server/hardware acceptance не заявляется.

## W02: публичный переход и границы подтверждения

Переиспользован `SpacecraftCallbacks.replay`, существующий `SoapTwin` и
`SoapAdapter`; новая native операция не вводилась. Добавлены
`plugins/scheduler/spacecraft/spacecraft_transition_api.py`, две поставляемые схемы,
`scenarios/spacecraft/transition_tasks.py` и общий шаг `check_spacecraft_transition`.
Вход фиксирует prefix/hash/state/time/goal/duration, выход сохраняет
фактические состояния, источники, duration/margin/issues/binary hash.
Неизвестные состояния и вычислительные сбои остаются UNKNOWN.

`plugins/twin/spacecraft/spacecraft_transition.py` переносит native сроки в обычный
feedback GDS. L2 cache учитывает полную объявленную модель; смена входов
внутри поиска запрещает прежний cache. Адаптер также учитывает Files/libs.
Полный динамический checker вызывает свежий rollout без изменения shared
cache flag. Старые SimulatorRequest/SimulationStatus не переопределены.

Прогон исходников: **91 passed**, 2.63 s. Проверка из установленного wheel:
**147 passed**, 4.69 s; весь verifier 6.323 s, peak RSS **265306112 B**.
147 включают W01 и архитектурные регрессии, это не дополнительные 147
уникальных новых тестов. Подтверждены **418 файлов RECORD**, импорт из wheel,
совпадение выбранных source bytes, HTTP runtime без научных jobs.

Артефакты: `build/certification/research-w02/{transition-api.xml,
installed-contracts.xml,wheel-check.json,wheel-check.log,build.log,install.log}`.
SHA-256 wheel:
`9b09c3fc23cd5a2a242b4bbc33493e3b5d48a5e126f731b19431e548223b37a8`.
Source tree:
`1083474be1c2f7255249193ab20d969e171269c56e0bfbd51cfa7b5114e6ca07`.
Сборка относится к незакоммиченным изменениям поверх исходного HEAD.

Тестовые файлы/процессы SOAP не моделируют динамику, поэтому native/science
приёмка не заявлена. По чтению upstream выявлена ограниченная точность
OutputInfo; несопоставимый округлённый срок даёт неизвестный результат,
а не ослабление допуска. По последнему указанию владельца дальнейшая работа
выполняется локально в прежнем memory guard; проверка сети не повторяется.

## W03: потоковые балансы и пересечения пределов

Переиспользованы C++ батарея/storage/RK4 и существующие FIFO/downlink/failure
модели. Новые общие `ResourceLedger` / `ResourceLedgerReport` находятся в
`plugins/twin/resource_ledger.py`; `SpacecraftResourceLedger` использует один
forward pass по общей сетке событий. `EvaluateResourceLedger` выбирает модель
через hook twin и сохраняет samples/violations в CAS. Отдельный лабораторный
прибор проверен без конфигурации КА и без правок domain/MSB/HTTP.

`spacecraft_resources.py` допускает sinks и отсутствие сохраняемого trace.
Полные счётчики по коду и серьёзности не теряются при ограниченной странице
нарушений. В тесте 600 коротких шагов сохранены пять диагностик и все 601
запись через sink; память не зависит от количества сохранённых строк.
Горизонт 1e9 s проверен только на трёх шагах с отменой до четвёртого;
это проверка ленивости, не длительная симуляция.

`spacecraft_thermal.py` локализует вход/выход за min/max: аналитически без
излучения, бисекцией прежнего RK4 при T⁴. Недопустимое начало интервала
не теряется при охлаждении к допустимому концу; общий граничный event не
дублируется. Прежние физические коэффициенты и принятая политика солнечных
панелей не заменены. Батарея сохраняет отрицательную расчётную величину;
резерв/критический порог имеют собственные моменты пересечения.

`spacecraft_battery.py` проверяет шину/КПД/пределы до SOAP. Ёмкость >70 Ah
допускается по согласованному явному паспорту, legacy вход сохраняет предел.
Новый ledger возвращает UNKNOWN при отсутствующей цене мощности действия,
обязательной тепловой модели или native телеметрии топлива. Отсутствующие
данные не становятся нулевыми и не маскируются физическим INVALID.

Агрегатные проверки независимо сопоставляют потоки/потери с изменением
энергии и памяти. Невязки и численные допуски сохранены; намеренное повреждение
конечного состояния обнаруживается. Проверены независимые/дублированные
600 Mbit/s каналы, FIFO, curtailment/КПД, source/stream parity, отмена,
MSB→CAS→reopen и отсутствие SOAP в resource-only задаче.

Финальная проверка установленного wheel: **245 passed**, 8.79 s;
verifier **11.854 s**, весь guard **15.032 s**, peak RSS **268120064 B**,
swap peak **0 B**. Число включает регрессии W01/W02, не складывается с их
прежними итогами. Runtime проверил **422 файла RECORD**, импорт и parity
изменённых модулей, пустой HTTP runtime; scientific jobs 0.

Артефакты: `build/certification/research-w03/installed-contracts.xml`,
`wheel-check.json`, журналы сборки/установки/проверки.
SHA-256 wheel:
`40089810a22b6c93c756830d9c3dd76690f886a69d9af9d9bdaa6eeffb8f76b9`.
Source tree:
`8a7bab59ef5bfe79deedb4ba2bd355de6f5661f46ec30d9da908cc5148b0ded7`.
Это незакоммиченная локальная поставка; native C++ расширение не пересобиралось.

Границы: ресурсный расчёт не подтверждает ориентацию/геометрию SOAP или науку.
Полный L3 пока материализует native telemetry; его потоковое чтение и
исследовательские экспорты должны быть согласованы в W07. Источники реальных
параметров, калибровка и научные P1–P8 ещё не приняты.

Локальная metadata-проверка W12 (`build/certification/research-w12/local-metadata.json`):
12 доступных CPU, 32547232 KiB RAM, container marker отсутствует,
`nvidia-smi` не установлен. Это не доказательство отсутствия физической GPU;
CUDA/PyTorch availability ещё не проверена. Параметры A100/256 CPU сервера
не приписываются этой машине.

Последующая локальная проверка W12 (2026-10-27,
`build/certification/research-w12/local-resource-receipt.json`) установила:
PyTorch **2.8.0+cpu**, CUDA build отсутствует, `cuda.is_available=false`,
видимых CUDA devices 0. Это не доказательство отсутствия физической NVIDIA GPU.
Фактический cgroup: memory.max=1073741824, swap.max=0,
cpu.max=`100000 100000`, pids.max=128, BLAS threads=1.
Affinity допускает CPU 0–11, но quota равна одному CPU; это разные ограничения.
Пик RSS процесса **207437824 B**, время **0.742 s**. Обучение не выполнялось.

## W07: зафиксированные протоколы и сохранённый анализ

Добавлены общие plugin-level `ExperimentProtocol` / `MetricDefinition`,
поставляемая JSON schema и records с units/scope/checks/usage/provenance.
Hashes защищают взаимные ссылки; ревизия не перезаписывается. Split по
families, явные priors, измеренные бюджеты и флаги prediction/identifiability
проверяются до включения в сравнение. Отсутствия остаются UNKNOWN/null.

Пять `ScenarioTask` через прежний `run_task` фиксируют протокол, создают
новую версию, анализируют выбранные records, читают сводку и экспортируют
файлы. CI строится по средним families; дубли matrix slots запрещены,
неполные пары и различия моделей/hardware учитываются отдельно. Общий
`family_interval` перенесён из training benchmark в `physics/statistics/statistics.py`
с сохранением прежнего import API и проверкой численного диапазона.

CSV, Parquet, JSON, TeX, SVG, PDF и PNG сохраняются в CAS вместе с hashes,
plotting code, версиями и ZIP. Parquet пишет порции до 1024 строк; нужен
optional extra `publication` (`pyarrow==21.0.0`). Неизвестные величины и
невалидные runs сохраняются. Проверены квота, отмена, очистка temporary,
отказ при изменении источника и read-only просмотр без пересчёта.
В отдельном Python `-I` SVG/PDF/PNG воспроизводятся побайтово без импорта APS.
Исправлены зависимость от порядка savefig и наложение подписи на ось,
выявленное визуальной проверкой PNG. Это literal fixtures, не научные runs.

Финальная проверка wheel: **281 passed**, **16.383 s**, без skips;
verifier **19.418 s**, guard **22.819 s**, process peak RSS **529784832 B**.
Число включает W01–W03 и training benchmark regressions. Проверены
**428 файлов RECORD**, source parity, импорт из установленного wheel,
пустой HTTP runtime. Scientific jobs 0. Запуск ограничен прежними
1 GiB RAM / swap 0 / CPU 1 / 60 s; эти пределы не повышались.

Артефакты: `build/certification/research-w07/installed-contracts.xml`,
`wheel-check.json`, `wheel-check.log`, `build.log`, `install.log`.
Wheel SHA-256:
`9da9a18b35f0f7bd94da833c235557128808649b83427e026d82a0b59747de4b`.
Source tree:
`eedfb3ce1d69684fa16b2cde1919d128a194d5c904d1148c294513f463397231`.
Исходники незакоммичены; native extension переиспользован без изменений.

Границы: нормализатор record не является исполнителем и не удостоверяет
произвольный source_ref. Ещё нужны реальные protocol cases через прежний
JobManager, связь с RunManifest, фиксированный runtime budget и измерение
полной стоимости метода. `compare_runs` пока держит records/pairs в памяти;
порционный export не означает потокового анализа. Чистое воспроизведение
P1–P8, scientific acceptance и внешняя hardware certification не заявляются.
API и точный смысл статистики — [протоколы](../reference/EXPERIMENT_PROTOCOLS.md).

## W05: физическая Single Dish модель

Добавлены сценарно независимые `physics/instrumentation/radiometry.py` и
`physics/statistics/linear_gaussian.py`, научные `radiometer_observation` / `radiometer_gls`,
поставляемая schema и паспортная конфигурация. На момент этой проверки реестр содержал
20 engines. Старый completion proxy сохранён отдельным профилем.
Новая метрика не зависит от priority/scientific_value и использует только
L3 executed usable intervals. Совместная additive covariance сохраняется;
синтетический шум создаётся отдельно от whitened least-squares оценивателя.
Rank deficiency/zero dof/unknown inputs не создают скрытого prior или нулевой ошибки.

`spacecraft_storage.py` сохраняет реально прочитанные FIFO участки с
action/band/group lineage. `spacecraft_delivery.py` пересекает stripes всех
необходимых групп. Начальные безымянные данные не объявляются научными;
отказ SSD не отзывает уже доставленные. В первичной реализации scope ограничивался
концом прогноза; текущая модель требует явных часов получателя (см. ниже).
Для composite mission исправлено превращение
UNKNOWN дочернего assessment в success. Обе модели вызываются через прежние
MSB synthesize/infer; нового HTTP или domain класса нет.

Аналитические проверки: зависимости от t/B/npol, independent on/off,
calibration floor полной covariance, два параметра, масштабирование единиц,
ранг, нулевая степень свободы, эмпирическая variance по 96 малым реализациям.
Проверены partial-science policy, параметры UNKNOWN, ground receipt,
полнота stripes, сохранение источников и pre-allocation memory rejection.

Проверка установленного wheel: **324 passed**, **16.722 s**, без skips;
verifier **18.487 s**, guard **20.435 s**, process peak RSS **534224896 B**.
Проверены **434 файла RECORD**, source parity и импорты из wheel,
пустой HTTP runtime. Число включает предыдущие регрессии, не складывается
с их итогами. Wheel:
`4bd7af7651e96d1ab69df26decc2b938d3acdf07d53cc359963ffdbc573e504b`.
Source tree:
`b50c94d2aac9e7ded495e15f7a59bf3aec7bd516a98b90bd146952f2428d24bb`.
Артефакты: `build/certification/research-w05/{installed-contracts.xml,
wheel-check.json,wheel-check.log,build.log,install.log}`.

После wheel-проверки отдельно выполнен **реальный SOAP propagate** на уже
установленной локальной сборке: существующий контрольный input, горизонт
3 s, шаг 1 s, без attitude commands; `SoapAdapter` из wheel, native timeout
15 s, прежний cgroup guard 1 GiB / CPU 1 / swap 0. Обновление и сборка не
запускались. Получен SUCCESS, native reported duration **0.051 s**, весь
вызов **0.998 s**, guard **1.165 s**. Пик RSS parent **76615680 B**,
максимум child processes **76484608 B**. Это не одновременный суммарный RSS.

Native binary SHA-256:
`214fec30d34205ec6bbfa7daccebea747d812921f4ed75c466c5eee27fe34374`.
Run ID: `20261027T111359.731996Z-c757d1138d`.
Receipt: `build/certification/research-w05/native-short.json`;
подготовленный input, raw outputs, issues и provenance — в
`data/system/simulators/soap/history/20261027T111359.731996Z-c757d1138d/`.
Сохранено предупреждение IGRF о 2014 годе вне встроенного диапазона;
magnetic torque в контрольном input выключен. Предупреждение не удалено.

Границы: трёхсекундный native контроль и отдельная модельная проверка
радиометра не составляют миссионный L1→L4 эксперимент P2. Реальных SEFD,
calibration covariance и instrument acceptance нет. Сквозные протоколы,
baseline matrix/robustness, остальные научные каналы и точная latency
остаются открытыми. [Контракт модели](../scenarios/spacecraft/RADIOMETRY.md).

## W07: реальное исполнение ячейки и конечный ресурсный receipt

`plugins/experiment/experiment/experiment_execution.py` подключает matrix view, worker/trainer case
и collector через прежний `run_task`. `ApplicationPlugin.experiment_families`
принимает доверенного исполнителя; `intent_evaluation` из
`plugins/experiment/experiment/intent_experiment.py` вызывает существующий MSB evaluate. Физический
case snapshot не заменяется методом; метод выбирает scheduler/GDS options
и repair_limit. Seed протокола назначается intent/scenario/GDS, отдельный
method seed запрещён. Научные метрики берутся из фактического результата.

Общие hooks `ScenarioTask.submission_budget` / `execution_requirements`
проверяются JobManager под project lock. Несовместимый override не создаёт job.
Нулевой simulator_calls — принудительный запрет; начальное измерение count=0
сохраняется до исполнения. Supervisor применяет CPU/BLAS и отключает CUDA
при gpu_count=0. GPU>0 сейчас отклоняется до enqueue: admission/VRAM collector
ещё не реализованы, это открытый W12, а не проверка GPU hardware.

`app/execution_receipt.py` фиксирует окончание child и hashes request/input/
RunManifest. Collector связывает raw outcome с сохранённым выходом manifest,
измерениями и версией протокола; изменённые файлы отвергаются. FAILED/CANCELLED
не исчезают, PAUSED остаётся незавершённым. Счётчик compute_budget вычисляется
из измерений; неизвестные ресурсы не становятся нулями. Disk означает
сохранённые job files и логический размер уникальных CAS outputs, не peak
filesystem usage. Список output refs готовит child, поэтому supervisor не
загружает крупный output-project.json. Отдельной per-job disk quota ещё нет.

При проверке найдены и устранены два текущих дефекта:

- GDS запрашивал дорогую астрометрию даже для стартов вне окна. Консервативный
  prefilter в `antenna_callbacks.py` отсекает их до геометрии; точные compiled
  windows и финальный checker не изменены. Проверены края и локальный origin.
- MSB replay терял RAM budget, из-за чего менялся `memory_estimate` внутри
  SyntheticDataset и его content name. Replay теперь использует сохранённый
  бюджет и отдельный target project. `budget_scope` не обнуляет активные
  счётчики и восстанавливает внешний контекст; несовместимый nested budget
  запрещён. Проверены `same_output=true`, неизменный source fingerprint и
  отсутствие failed steps.

Source проверки: 60 queue/budget contracts; 80 из 81 worker/antenna regressions
прошли до обнаружения replay-дефекта, оставшийся replay затем прошёл отдельно.
Первый объединённый запуск был остановлен guard через 60 s: он последовательно
выполнял несколько настоящих GDS jobs. Это не успешный прогон. Отдельный case
первоначально превысил 30 s; bounded profile локализовал geometry/tracking
в domain compilation. После prefilter реальный case прошёл: GDS, antenna twin,
synthetic delays, EOP inference, collector и защита hashes. Это четыре scans
на synthetic сети с явным prior, не приёмка реальной сети ПВЗ.

Установленный wheel проверен тремя отдельными bounded командами:

| Проверка | Tests | Pytest | Verifier | Peak RSS процесса |
| --- | ---: | ---: | ---: | ---: |
| Protocol/export/queue contracts | 91 passed | 10.261 s | 11.897 s | 364199936 B |
| Case execution и отрицательный budget case | 8 passed | 28.053 s | 30.171 s | 236539904 B |
| Реальное journal reproduction | 1 passed | 14.775 s | 17.099 s | 254984192 B |

Это 100 выбранных проверок, не добавочные 100 к прежним totals. Child процессы
case/replay также импортируют этот wheel через закреплённый PYTHONPATH;
родитель запускается с `-I`. Проверены 437 RECORD файлов, source parity,
20 engines, HTTP runtime на пустом проекте. Scientific jobs=0 внутри runtime
check не относится к отдельным настоящим jobs теста case/replay.

Артефакты: `build/certification/research-w07-execution/installed-{contracts,case,replay}.xml`,
`wheel-{contracts,case,replay}.json`, build/install logs.
Wheel SHA-256:
`0671bba7b0833ae8d4210406c24debd2b20e58e879de5604f172cb512d3ca4ba`.
Source tree:
`ef3930d694bfe4b0994b118186f76cc9b3ac0c89580fb3a48eb14712fe58c983`.

Добавлен `scripts/reproduce_tiny_study.py`: отдельный prepare → run одной
ячейки → collect/export, без импорта tests. На момент этого receipt сам
script ещё не исполнен; clean environment и полная двухметодная матрица
этого примера не заявлены. Следующая проверка должна выполнить этот маршрут
и сохранить действительные publication artifacts, а не ещё один literal fixture.

Открыто: большие матрицы пока материализуются, нет GPU admission/VRAM collector,
disk peak/hard quota и всех научных family providers. Также требуется расширить
software_manifest: текущий общий packages содержит только msb_arch/jsonschema/
referencing; остальные численные библиотеки частично объявлены engines и
export manifest. Полный состав численных runtime dependencies ещё не гарантирован.

## W07: чистая установка и воспроизводимый контрольный протокол

Предыдущий пробел dependency inventory устранён: `app/provenance.py` читает
транзитивные зависимости локальной distribution metadata с environment markers
и extras приложения. NumPy/SciPy/Astropy/PyERFA/GDS входят в software_manifest;
отсутствующие optional packages остаются null, посторонние пакеты не включаются.
`packaging==26.3` объявлен прямой зависимостью. Проверены cycles, markers,
missing extras и изменение версии. Пустой legacy journal без вычислений
можно повторить без budget; непустой требует сохранённого бюджета.

Supervisor/child теперь сверяют package root до загрузки научных движков.
Фактический путь записывается отдельно от hardware identity. Positive/negative
проверки пройдены. В новом venv отсутствуют system-site-packages, editable
install, PyTorch и pytest. Runtime + publication установлен из wheelhouse
с `--no-index` под repository constraints; HTTPX добавлен для runtime checker.
Проверены 437 RECORD файлов, 20 engines и HTTP. Runtime verification:
4.593 s, peak RSS 226504704 B. Это чистая runtime установка с переиспользованными
native wheels, не пересборка C++ toolchain с нуля.

`scripts/reproduce_tiny_study.py` выполнил prepare → два отдельных run → collect.
Оба jobs созданы до первого исполнения из одинакового input-project. Четыре
synthetic scans, одна сеть/seed и явный prior. Методы отличаются только
неиспользованным repair allowance: это reproduction control, не соревнование
двух разных оптимизаторов. Оба COMPLETE, обе записи VALID.

| Метод | Job ID | Worker wall | CPU | Sampled peak RSS |
| --- | --- | ---: | ---: | ---: |
| reference | `0c3ee2efadcb45859680063fafcc890a` | 8.853 s | 8.410 s | 169574400 B |
| candidate | `8d71f862acbd4c289c552b25c89a4387` | 8.443 s | 7.990 s | 171835392 B |

Оба child импортировали clean wheel; CPU/BLAS=1, CUDA отключена, SOAP calls=0.
Формальная posterior sigma xp у обоих **4.163974976170199e-08 rad**;
изменение науки 0. Одна family не даёт CI. Разница wall 0.411 s не доказывает
ускорение; research_conclusion_supported/manuscript_ready остаются false.
Получены JSON/CSV/Parquet/TeX/SVG/PDF/PNG, ZIP 149262 B. Проверены 16 hashes,
ZIP contents и четыре измерения CSV/Parquet. Шесть графических файлов
воспроизведены побайтово standalone plotting.py без импорта APS/повтора науки;
PNG осмотрен, подписи и отсутствие CI читаемы.

Артефакты: `build/certification/research-clean/{environment.json,installed.lock,
reproduction.json}`, `study/{protocol.json,study-index.json,study-result.json,
publication/}`, штатные job manifests/receipts. Build outputs игнорируются Git;
reproduction script находится в исходниках. Wheel SHA-256:
`63234f9792edee7615f4910e82e7284f4f6813af60cce394ceea7ec633c1ad51`.
Source tree: `d7a20df1f141d3274181a96a9e40e5b097c4209ab1c001c5f524106b8d390b0e`.
Protocol: `ace0fc9bfbf56383d092f1b5142ea1fee865bb7d088711956d1df0b1924754a2`.

Это не clean clone/source build и не приёмка реальной сети ПВЗ. Полные P1–P8
матрицы, independence/uncertainty evidence, GPU admission, disk peak/quota
и большие streaming batches остаются открытыми.

## W05: часы получателя, пакетные продукты и AoI — 3 ноября 2026

Общий `physics/data_transport/fluid_fifo.py` строит причинное кусочно-линейное отображение
времени производства в время передачи. `spacecraft_delivery_clock.py`
читает явный параметр задержки из привязанного паспорта. `data_delivery_events`
сохраняет время передачи и поступления; readout из FIFO сам по себе больше
не доказывает ground availability. При отсутствии часов — UNKNOWN.

`packet_delivery` использует исполненные наблюдения и маски пригодности,
формирует полные продукты action/band с ID, независимым от расписания передачи.
`data_freshness` считает уникальные пригодные байты, сроки, задержку и отдельные
часы потоков. Неполная история и неизвестное начальное состояние не заменяются
нулями. Исправлен случай пустого набора наблюдений с другим receiver_id:
история постороннего получателя не становится полной.

`solar_events` оценивает явно предоставленные скалярные измерения по порогу
и достаточной экспозиции, затем сопоставляет детекции с каталогом.
Детектор не читает truth. На стороне получателя он повторяется только для
доставленных и обработанных измерений. Forward solar observer, реальные
каталоги/отклик прибора и композиция основного аппарата/ОАИМ остаются открытыми.

Нерадиочастотные группы, их мощность и криозависимости задаются явно.
Encoded темп записи берётся из типизированного паспорта и использует прежнюю
шину/маршрутизацию SSD. Legacy real/IQ контракты сохранены.
[Контракт и область применимости](../scenarios/spacecraft/DELIVERY.md).

Новый шестисекундный контроль проходит ресурсный расчёт → public MSB
synthesize → infer: продукт 20 byte, генерация 2 s, поступление 4 s,
средний возраст до 6 s — 14/6 s при известном нулевом исходном возрасте.
Также проверены поздний/неизвестный приём, испорченные кадры, изменение
расписания передачи, неверные паспортные единицы, мощность и аппаратные отказы.
Исходники: **55 passed**, 4.058 s. Установленный wheel: **262 passed**,
19.156 s; весь verifier 20.882 s, guard 22.934 s, process peak RSS 324657152 B.
Число включает существующие регрессии и 66 проверок интерфейса/паспортов;
эти результаты не складываются как независимые тесты.

Все поставляемые Python/JSON/JS/HTML/CSS сверены с исходниками, импорты —
из wheel. Runtime проверил 445 файлов RECORD, 23 движка и HTTP;
scientific jobs — 0. Wheel SHA-256:
`ab96e438390405e98952581fb09e996dd0f1b8d778052b134ef4d6496daf2c91`.
Source tree SHA-256:
`ee06546eceb5fed38ec620b1ebf61b18f497f6c2d6aa10ae8574407a0a777792`.
Артефакты: `build/certification/research-w05-delivery/{installed-contracts.xml,
wheel-check.json,wheel-check.log,build.log,install.log}`.
Это локальные синтетические контракты, не научная/серверная приёмка P1–P8.
Полный объём ТЗ и итоговый коммит остаются открытыми.

## W05: прямая модель солнечных измерений — 3 ноября 2026

Добавлен `solar_observation` с поставляемой схемой `solar-observer-1.0`.
Переиспользованы executed actions, маски L3, калибровочная политика,
паспортные единицы и общий FIFO receipt. Дополнительные HTTP/MSB операции
и предметные классы domain не вводились.

`physics/instrumentation/temporal_measurement.py` вычисляет средний кусочно-постоянный
сигнал по пригодной экспозиции и RMS независимого белого шума. Временная
кривая источника отделена от каталога событий и detector response. Пробел
в измеряемой части кривой, неизвестные шум/источник остаются UNKNOWN.
Seed привязан к приобретению данных, поэтому изменение передачи не
пересэмплирует измерение. Сигнал, формальная sigma, random key и причины
неизвестности сохраняются в diagnostics; fidelity явно синтетическая.

Контроль использует объявленную EUV группу, 6 секунд ресурсного расчёта,
20 byte, приём в 4 s. Сигнал 2/10/2 W/m² даёт среднее 6 W/m² за 2 s;
с учётом обработки 1 s задержка обнаружения от события в 0.5 s равна 4.5 s.
Изменение truth/порога не меняет сигнал. При пропуске экспозиции источник
не заполняет гап; после конца окна обработанные данные не считаются доступными.
128 реализаций проверяют empirical variance при sigma_ref=2 и T=2 s.
Числа относятся только к fixture, не к лётной аппаратуре.

Фокус исходников: **43 passed**, 5.84 s. После выбора пересекающей
экспозицию части кривой двоичным поиском и окончательной проверки диапазона
собран новый wheel: **287 passed**, 23.455 s, без skips. Verifier 25.053 s,
guard 26.969 s, process peak RSS 316747776 B. Сверены все поставляемые
Python/JSON/JS/HTML/CSS с исходниками, импорты из wheel, 448 файлов RECORD,
24 движка и пустой HTTP runtime; scientific jobs — 0. Все команды под
прежним local guard, без обучения, настоящей миссии или native SOAP.

Wheel SHA-256:
`c5b109051ce15c66102ae1fe2260be5793247c53d1280162c23ae4b3131454fb`.
Source tree SHA-256:
`576f08019da314c460fc5f43012842ff4ae19defdbb8dd1a155e32c4f4f763dd`.
Артефакты: `build/certification/research-w05-solar/{installed-contracts.xml,
wheel-check.json,wheel-check.log,build.log,install.log}`.
[Описание модели и границы](../scenarios/spacecraft/SOLAR.md).

Остались реальные временные ряды/каталоги и отклики, отдельные композиции
основного аппарата/ОАИМ, cadence/downlink baselines, native подтверждение
и парные научные серии. Малый ресурсный→L4 путь не закрывает P4 или весь W05.

## W07: сохранение неизвестного научного исхода — 3 ноября 2026

В `IntentEvaluationFamily` найдено повышение непустого non-proxy результата
до научного VALID, если его метрики не содержали `identifiable=false`.
Так терялся явный `inference.status=UNKNOWN` солнечной модели или AoI.
Теперь общий helper `science_check` сохраняет отрицательные и неизвестные
исходы, а общий VALID требует structural/dynamics/science VALID и допустимого
pipeline. Legacy оцениватели без поля status сохраняют прежний rank/fidelity
контракт. Конечные известные диагностические значения остаются в записи;
UNKNOWN запуск исключается из научных пар, не превращаясь в нулевой успех.

Регрессия использует реальные малые solar/delivery модели с неизвестным
откликом или другим получателем, затем общий run_record/compare_runs.
Проверен и прежний положительный worker → receipt → collect путь антенны.
Исходники: **31 passed**, 27.43 s. Установленный wheel: те же 31 проверки;
verifier 29.190 s, guard 30.799 s, process peak RSS 239742976 B.
Дочерний worker использовал установленный пакет через PYTHONPATH и штатную
проверку package root. В тесте выполнен один малый worker job, simulator_calls=0;
отдельный runtime check не запускал научных jobs. Проверены 448 файлов RECORD,
24 движка и source parity. Native SOAP, обучение и серверная приёмка отсутствуют.

Wheel SHA-256:
`eee2f826c3ed32133556ef30dacc45ca06b10e87ac99f9dd1f9dafbb3cd823ac`.
Source tree SHA-256:
`fd993a9ecc48676a0eb6504683c2537398cda0f91f8e4f8514ed0bd05052772c`.
Артефакты: `build/certification/research-w07-outcome/{installed-contracts.xml,
wheel-check.json,wheel-check.log,build.log,install.log}`.

В этой итерации также закреплены новые требования владельца к W11 в ТЗ,
GOAL и `docs/ux/SCENARIO_WORKSPACE.md`: общий UX крупных L1–L4/training
модулей, минимум уникальных окон и действий, календарное редактирование,
обязательные категории всех кнопок. Новый UX ещё не реализован; его
контракт не засчитывается как браузерная приёмка восьми сценариев.

## P4/P5: независимые объекты и совместный ресурсный допуск — 3 ноября 2026

Добавлен общий `plugins/experiment/experiment/asset_studies.py`: immutable `asset-study-1.0`,
`create_asset_study` и `evaluate_asset_study` через прежний run_task.
Несколько обычных ExperimentIntent сохраняют свои состояния/модели;
совпадение эпохи/горизонта и hash проверяются при чтении. После независимого
планирования общий ConcurrentResources проверяет явные привязки ресурсов,
ёмкости и доступность. При конфликте полного исполнения планов нет.
L2 по-прежнему может использовать собственные native transition probes.

`scenarios/spacecraft/solar_monitor.py` собирает main/ОАИМ из явно подготовленных задач,
не назначая неизвестную аппаратуру или параметры связи. У двух приборов
разные instrument_id. По умолчанию запрошен SOAP_dynamic; ресурсный control
не удовлетворяет этому scope. Метрики/состояния сохраняются раздельно,
произвольного общего science score нет. UI-окна или новые domain классы
для этого механизма не добавлены.

Через реальные MSB save/open/run_task проверены два шестисекундных ресурсных
расчёта и solar L4. Входные состояния АКБ различаются на 10 Ah и сохраняют
это различие; задержки обнаружения составляют 4.5 и 3.5 s. Общая станция
ёмкостью 1 блокирует конфликтующие контакты до вызова обоих тестовых twins.
Отдельно проверены unit conversion bit/s→kbit/s, соседние полуоткрытые
контакты, недоступность станции, отмена, изменённый snapshot, разные эпохи
и невозможность получить native scope из ресурсного результата.
Планировщик в fixture фиксирует заданные окна, twin имеет явный
resource_model_control. Это не native миссия и не поиск оптимального плана.

Фокус исходников: **40 passed**, 7.27 s. Установленный wheel: **315 passed**,
22.674 s; verifier 24.293 s, guard 26.102 s, process peak RSS 328863744 B.
Проверены 450 файлов RECORD, 24 движка, совпадение поставляемых source bytes,
импорты из wheel и пустой HTTP runtime. Все проверки выполнены локально
под прежним guard; научные worker jobs, native SOAP и обучение не запускались.

Wheel SHA-256:
`895062f0e30148b982d2124dad2858b446059d10d27b0c192f6f335d41f6051d`.
Source tree SHA-256:
`f6471499c9e2bc5deae3bef6ec3e261dd09c44b615ad7eebd2e3d28d55b2bdce`.
Артефакты: `build/certification/research-w05-assets/{installed-contracts.xml,
wheel-check.json,wheel-check.log,build.log,install.log}`.
[Контракт](../reference/ASSET_STUDIES.md).

Остаются совместный scheduler/repair, реальная конфигурация и pointing
солнечных аппаратов, cadence/downlink baselines, общий каталог получателя,
маршрутизация и межаппаратные передачи, несколько L4 каналов на одно
исполнение, native и научная приёмка. Полный объём P4/P5 и итоговый коммит
по всему ТЗ не закрыты.

## W04/P4/P5: жадная координация общей станции — 3 ноября 2026

`plugins/scheduler/shared_contacts.py` реализует ограниченный first-fit
для выбранных контактов фиксированной длительности. `asset-study` теперь
явно хранит planning; старый снимок без поля сохраняет hash и independent
семантику. Порядок asset_id/goal_id и max_checks задаются данными.
Исходные окна, длительность, временная сетка и ресурсы не ослабляются.
Защищённые/прошедшие/включённые в блоки контакты не перемещаются этим методом.

После выбора окон заново вызываются штатные локальные планировщики.
Проверяются сертификаты, сохранность выбранных стартов/длительностей и
общая занятость фактических итоговых расписаний. Даже перенос невыбранного
бронирования при локальном replan не обходит общий допуск. При неуспехе
поиска или исчерпании числа кандидатов полные twins не запускаются,
результат UNKNOWN не выдаётся за доказанную невозможность миссии.

В малом контроле два 2-секундных контакта общей станции получают [2,4)
и [4,6). Первый аппарат успевает передать обнаружение с обработкой к концу
6-секундного окна, второй — нет; изменение порядка меняет эти роли.
Сигналы источников сохраняются равными 6 W/m². Это измеренные результаты
синтетической ресурсной/L4 модели, не прогноз реального солнечного прибора.
Горизонт 1e9 s использован только в селекторе: три проверки кандидатов,
без перебора временной сетки, native или долгого ресурсного расчёта.

Проверены бюджет, отсутствие слота, окна станции, разные временные кванты,
защищённый контакт, legacy snapshot, повторное локальное планирование и
защита от замены выбранного старта. Фокус: **33 passed**, 5.44 s.
Установленный wheel: **326 passed**, 27.031 s; verifier 28.931 s,
guard 30.932 s, process peak RSS 318058496 B. Проверены 451 файл RECORD,
24 движка, source parity и пустой HTTP runtime. Все проверки локальные
под прежним guard; научные worker jobs, native SOAP и обучение не запускались.

Wheel SHA-256:
`7606fa640032aa30e6d6466ebc4c121e97f260ed6ef34b222881089727e55cd4`.
Source tree SHA-256:
`fb5342ba2a220706a490635463369edbc0ad775be8616ebbd34807d5da4b2855`.
Артефакты: `build/certification/research-w05-contacts/{installed-contracts.xml,
wheel-check.json,wheel-check.log,build.log,install.log}`.
[Описание политики](../reference/ASSET_STUDIES.md#ограниченная-координация-контактов).

Координатор не заявляет глобальную оптимальность, полноту поиска или
совместное решение динамики всех аппаратов. Полные baseline protocols,
физические входы/P4 pointing, native прогоны, межаппаратные маршруты,
несколько научных каналов и общий каталог получателя остаются открытыми.

## W05: несколько L4 каналов одного исполнения — 3 ноября 2026

`plugins/science_channels.py` добавляет общий `analyze_execution_channels`
для сохранённого TwinRunResult и read-only `science_channels_view`.
Выбираются только зарегистрированные observation/science пары, все ID
разрешаются до генерации. Исходное исполнение и schedule hash проверяются;
L4 профиль меняется только у производного dataset. Source execution hash,
seed и implementation digests сохраняются отдельно для каждого канала.
Нового L3, предметной MSB операции или HTTP route нет.

`asset-study` принимает дополнительные analysis_channels для объекта;
первый канал совпадает с исходным основным профилем, сохраняя смысл прежних
полей metrics/dataset_name/science_name. Остальные оценки доступны отдельно;
общий science status учитывает каждый выбранный канал. UNKNOWN AoI не
маскируется VALID детектором событий. Учитывается прежний evaluation_status
оценивателя, включая недостижение порога информации ПВЗ. Freshness engine
теперь передаёт bind_run_control в уже существующие циклы обработки/AoI.

Проверены MSB save/open, неизменность источника, wrong-lineage rejection,
preflight неизвестного движка до первого observer, отказ на повтор пары,
hash сохранённого отчёта, read-only просмотр и отмена. Малый двухаппаратный
контроль выполняет ровно два ресурсных twins и четыре L4 канала: задержки
обнаружения 4.5/3.5 s, средний AoI 14/6 и 2 s, по 20 byte уникальных
пригодных данных. Source/twin fidelity синтетическая, native dynamics нет.

Фокус исходников: **35 passed**, 7.00 s. Установленный wheel:
**336 passed**, 26.303 s; verifier 27.947 s, guard 29.850 s,
process peak RSS 327622656 B. Сверены 452 файла RECORD, 24 движка,
поставляемые source bytes и импорты из wheel; пустой HTTP runtime прошёл.
Все проверки под прежним local guard; научных worker jobs, native SOAP
и обучения в этом прогоне не было.

Wheel SHA-256:
`583d7a7b463db3ea26f58e291f7d8695a87a11a158e7e53b3f385feee6b0441a`.
Source tree SHA-256:
`779872a422cd9949590de8b39b7e85e7352aea6ba94fc0f012663fc82cbbf1b4`.
Артефакты: `build/certification/research-w05-channels/{installed-contracts.xml,
wheel-check.json,wheel-check.log,build.log,install.log}`.
[Контракт общего L4](../reference/SCIENCE_CHANNELS.md).

Открыты общий каталог получателя/маршруты P5, реальные P4 входы/pointing,
полные протоколы сравнений и native/научная приёмка. Общий L4 механизм
не закрывает восемь исследовательских задач или их UI-приёмку.

## P5: общий каталог получателя и причинность начального AoI — 3 ноября 2026

`plugins/experiment/experiment/receiver_collection.py` собирает delivery datasets сохранённых
научных каналов одного asset-study. Проверяются ссылки/hashes study,
результата, execution и dataset; альтернативные прогоны не смешиваются.
Продукты объединяются по глобальному ID с проверкой содержания, streams
по умолчанию независимы. Эквивалентность потоков требует явной карты и
source_ref. Неполный состав объектов оставляет полные метрики UNKNOWN.
Сценарий data_delivery содержит только общий анализ получателя, без копии
физических ресурсов одного из аппаратов и без нового L3.

В asset-study добавлен asset_study_context в provenance входа и расписания.
Равные численные входы больше не теряют принадлежность разным объектам при
хранении по содержимому; физический schedule hash не меняется от метаданных.
Проверены save/open с принудительным CAS, несовместимые продукты/получатели,
порядок источников, память/отмена, частичный выбор и блокировка другого мира.
Два аппарата дают 40 byte уникальных продуктов; копия одного продукта
учитывается один раз. Общая история не объявляет число радиопередач из
количества дублирующихся записей журналов.

Исправлен AoI при неизвестном начальном состоянии: receipt с generation
раньше начала окна не доказывает, что у получателя не было более свежей
версии. Приход версии generation >= start разрешает неизвестность с этого
момента. Известный фрагмент истории до окна не подменяет полный initial state.

Фокус: **49 passed**, 7.59 s. Установленный wheel: **349 passed**,
29.403 s; verifier 31.053 s, guard 32.923 s, process peak RSS 328343552 B.
453 файла RECORD, 24 движка, source parity и пустой HTTP runtime проверены.
Отдельный установленный worker-контроль: **1 passed**, 2.152 s, verifier
4.400 s, guard 4.907 s. Реальный infer job завершён, simulator_calls=0,
CPU affinity 1; CUDA явно отключена в контроле. Это не GPU-приёмка.
Первый вариант worker-теста передал неподдерживаемые поля disk/GPU в
обычный compute_budget и был отвергнут до запуска; тест исправлен под
существующий контракт, пределы не повышались.

Wheel SHA-256:
`239011731bc15312aabc7350b6bd185e4c99c27ed4c0ce0bd165ddff0011fe31`.
Source tree SHA-256:
`28d1ed8ee7f62564788f186e6ffbe4d6832827aa73573d8f2ac93538273ef277`.
Артефакты: `build/certification/research-w05-receiver/{installed-contracts.xml,
installed-worker.xml,wheel-check.json,worker-check.json}`.
[Контракт получателя](../reference/RECEIVER_COLLECTION.md).
Маршрутизация/relay dynamics, реальные P4/P5 входы, native и полная научная
приёмка остаются открытыми. Общая цель и итоговый коммит не завершены.

## P3/W05: раздельная информация данных и prior — 3 ноября 2026

Общий physics/statistics/linear_gaussian.py теперь поддерживает явно заданные Gaussian
covariance/PSD precision и mean prior. Матрицы отбеливаются полной covariance;
оценка получается least squares, covariance — SVD. PSD precision с плоскими
направлениями не заменяется большой выдуманной дисперсией. Roundoff-моды
плотной вырожденной precision не создают слабый prior. Ранг данных сохраняется
отдельно от posterior rank; при отсутствии идентифицируемости covariance
не подменяется псевдообратной. Без наблюдений оценка не создаётся из prior.

FisherScienceEngine переиспользует общий оцениватель. Прежний identifiable
относится к объявленной задаче с явным prior; data_identifiable показывает
состояние одних наблюдений. Введены sampling covariance/sigma при фиксированной
истине и центре prior, ошибки реализации и модельные bias/MSE. Truth используется
только после решения. При prior обычный reduced chi-square не объявляется;
science_ready_time_s остаётся null без транспорта/корреляции/processing.

Prefix информации сохраняет полную корреляцию задержек и обновляет QR-фактор
по завершённым сканам; data/posterior rank и covariance получают через SVD.
Будущие строки не попадают в ранний prefix. Перестановка записей и независимое
решение малых коррелированных задач проверены. Covariance нормируется в
объявленных scales, legacy mean prior=0 отмечен в provenance.

Аналитический скалярный контроль: variance наблюдения и prior по 1,
posterior variance=1/2, sampling variance=1/4; при фиксированной истине 4
среднее оценки равно 2. 512 реализаций проверяют этот bias и разброс.
В EOP-контроле xp смешан с clock: data rank=3, posterior rank=4 благодаря
явному prior только на nuisance. Удаление prior сохраняет UNKNOWN.

Фокус новых и прежних контрактов: 70 passed до финального дополнения
precision-rank контроля. Окончательный установленный wheel: **152 passed**,
22.845 s; verifier 24.475 s, guard 26.161 s, process peak RSS 341057536 B.
Проверены 453 файла RECORD, 24 движка, source parity, импорты из wheel и HTTP.
Две старые заглушки тестов training labels не передавали обязательные
Single Dish goals/fractions; их входы приведены к существующему контракту,
production поведение программы не ослаблялось.

Отдельно прошёл установленный реальный worker → receipt → collect контроль
антенного intent: **1 passed**, 25.91 s; verifier 27.978 s, guard 28.429 s.
Native calls=0, фиксированные CPU/BLAS/бюджеты и совпадение package root
сохранены. Это малый synthetic pipeline, не реальная геодезическая кампания.

Wheel SHA-256:
`18eecf8c7f6309ec9814a623c9435205ca076ef0da22b838a09528d1a74cbe2b`.
Source tree SHA-256:
`00501c401b727b8570bf0a4cd18b6b1cfe34f3ce93a20824495ed47aef5a1681`.
Артефакты: `build/certification/research-w05-eop/{installed-contracts.xml,
installed-worker.xml,wheel-check.json,worker-check.json}`.
[Модель, поля и источники](../scenarios/antenna/EOP_ESTIMATION.md).

Открыты независимый нелинейный forward контроль, реальные источники и сети,
полная baseline/ensemble матрица, транспорт/корреляция/processing и научная
приёмка P3. Остальные P1–P8 и W00–W12 не снимаются этими проверками.
