# Текущая работа APS

20.11.2026. Полная Goal `goal/TZ_FULL.md` вновь активна по указанию владельца. G0/G1 приняты в прежних
срезах; G2/G3/G4 частичны. Матрица 0/45, независимые T/P/S/D сохраняются.
Коммит завершения — после проверки всей цели; сейчас не создаётся.

## Продолжение G4: трёхстороннее слияние принятого графа и личного кода

Начат source-merge: свой baseline, HEAD и рабочие правки находятся в
build/verification/app/g4/source-merge. Принятые исходники получают внутреннюю
связь source_parent; публичный read_source её не раскрывает. Workspaces
проверяет общую базу, сравнивает base/local/incoming через штатный Git,
сохраняет личный preview в CAS и применяет результат с fencing версии файлов
и ветви. Это не публикация нового графа и не выполнение пользовательского кода.
Source scopes/форматы не объединяются молча. Личные посторонние файлы остаются.

Реализованы /merges, /merges/{id}/file, /merges/{id}/apply и две команды IDE.
Конфликт открывается штатным `_open.mergeEditor` из закреплённого code-server;
локальная запись использует versioned WorkspaceEdit с повторной проверкой
буферов. Удалённый сервером файл остаётся локальной личной копией. Потерянный
ответ повторяется по прежнему ключу; более новый локальный текст не затирается.
Прошли source service (6 cases), integration (12, с повторами), HTTP (1)
и 10 Node cases. Настоящий browser-конфликт прошёл в browser-queue: правка
того же вызова через HTTP и IDE, штатный Merge Editor, сохранённый локальный
комментарий, новая публикация и очередь. Контрольная фаза закрыла браузер/API
до старта worker: 51.984 s/768.02 MiB, page errors 0. Затем один непрерывный
worker в отдельном local_check завершил все пять шагов: 6.602 s/241.80 MiB.
finish_hosted_queue.py требует успешный terminal control log и QUEUED,
отказывается перезапускать RUNNING/COMPLETE. Это штатная асинхронная граница,
не продление лимита вычисления. Все прежние browser-* ошибки/timeout сохранены.
Конечный consumer — source-merge/app; VSIX — source-merge/extension-final,
установлен в installed-extensions-final. На нём browser-final повторил маршрут:
56.739 s/728.85 MiB (редактор/очередь), 6.606 s/240.77 MiB (полный worker).
33 installed cases, 10 повторных cases в частном PostgreSQL и 11 Node cases
прошли; runtime/package, pip check и документация также PASS. Протокол —
source-merge/acceptance.json. Четыре исходные правки владельца и src/planner
сохранены. Известные handles завершены. A06/A29/A30, world/goals snapshots
и вся Goal остаются открыты.

## Текущий запрос: убрать старую оболочку и усилить приёмку

После краткой паузы владелец возобновил Goal. Снимок HEAD/правок, карта
109 Python-модулей app и инвентаризация 39 файлов старого frontend
(314096 bytes) — build/verification/app/cleanup-acceptance. Старые ui,
legacy_views и views.py удалены; нужные функции InputForm/выбора модулей
перенесены в чистые ESM-модули React без DOM-adapters/globalThis. Корень
перенаправляет на /workbench/. Предметные/legacy HTTP API и внешний контракт
WebExtension сохранены. 11 проверок удалённого DOM-renderer сняты, проверки
нужных selectors перенесены; численные/API проверки не удалялись.

В меню динамики и инспекторе входа теперь показан внешний двойник L3 и
роль оракула L2 по capabilities. Штатная антенная кинематика отдельно
отмечена как общая модель planner, не автоматическая замена выбранным L3.
COMPUTATIONAL_ACCEPTANCE добавляет A29/A30: девять направлений и все
комбинированные туториалы вычисляются через все синхронизируемые интерфейсы;
S08 меняет форму/состояние КА при фиксированном плане. POST_ACCEPTANCE
задаёт следующую цель памяти после приёмки; она ещё не начата.

Проверены сборка React, shared helpers (7 source cases), группы API 16+15
source cases, а также четыре installed случая композиции/календаря/L5 и
привязки физического параметра. Объединённая прежняя группа api-source
достигла 60 s и не считается PASS; последовательные группы завершились.
Конечный consumer — cleanup-acceptance/release, planner остаётся отдельным
wheel. Browser-release: восемь антенных шагов COMPLETE; меню антенны и КА,
корень / → /workbench, неизменность ревизии при открытии меню проверены.
27.639 s/599.39 MiB kernel peak, ошибок страницы нет. Снимки — antenna-twin.png
и spacecraft-twin.png. Installed runtime/package contents прошли.
Синхронизация произвольного генератора геометрии/снимков остаётся открытой;
весь A29/A30/S08 не принят этими малыми проверками.

Финальный протокол cleanup-acceptance/acceptance.json: 60 разных Python cases
(source и installed), 25 frontend cases, browser-release, runtime/package,
pip check и документация прошли. Дополнительно повторены 19 installed случаев
graph/code roundtrip, сохранности свободного Python и очереди. В wheel нет
старых UI-файлов; src/planner и четыре исходные правки владельца не менялись.
Состав A29 закреплён в computational-scope.json: 9 направлений и 18 текущих
комбинированных туториалов; их общий статус NOT_RUN. Промежуточный app/venv
удалён; для продолжения — cleanup-acceptance/release/venv. Goal активна.

Последнее уточнение: проверена связь ObservationGoal.target_id → объект
каталога/мира и Action.goal_id → задание. В docs/planner/experiment/README.md
описаны разные владельцы физических свойств, окон и назначенного времени.
PROJECT_CODE закрепляет основную таблицу заданий с объектом в строке;
контекстное описание без обязательного перехода в каталог пока требование,
не реализованный UI. API и физические данные этим уточнением не менялись.
Проверка документации прошла: 134 документа/66 туториалов, 19.23 MiB peak;
протокол — project-source-v2/goal-object-docs.log. Это структурная проверка
документации, а не исполнение туториалов; git diff --check также прошёл.

Начальные протоколы project-source v2 для manifest/regions и CST-правок:
project-source-v2/roundtrip-second — 14 passed;
integration-base — 50 passed; workspace — 3 passed. Все три протокола завершены
успешно в local_check; app source использует установленный planner из
hosted-ide/release. Конечные installed/browser/worker протоколы приведены ниже;
сами начальные проверки их не заменяют.

Продолжение v2: новая рабочая область переносит manifest и все объявленные
файлы, включая source_origin после правки графа. Расширение сохраняет проекцию
одной Git-правкой, использует bindings manifest, выбирает реальный файл SourceMap
и проверяет весь набор перед запуском. Частичная публикация, потерянный ответ,
несохранённая правка и удалённый локальный manifest проверены Node cases.
В project-source-v2/installed.xml — 36 installed app cases PASS; extension-second.log
— 7 Node cases PASS. Настоящий worker закрепил bundle в RunManifest и завершил
регион inspect после последующей правки личного файла (в составе installed cases).

На конечном consumer project-source-v2/release браузерный маршрут v2 прошёл
в browser-timed: полный main.py изменён в настоящем code-server внутри APS,
manifest/регион принят, четыре антенных шага завершены после закрытия IDE.
49.837 s/794.56 MiB kernel peak, page errors 0. Это selected_function_region,
а не исполнение всей программы или синхронизация функций мира/целей.
VSIX — extension-final. На конечном wheel повторены 27 installed cases,
включая приём/отказ больших сообщений WebSocket: 22.85 s/326.83 MiB.

Реальный дефект шлюза: редактор передавал 14 417 762 байта, прежний предел
8 MiB закрывал соединение. Теперь предел 16 MiB согласован с Uvicorn;
текст считается по UTF-8 байтам, превышение отклоняется, отзыв доступа сохранён.
Проверки cgroup остаются 1 GiB/60 s. Ошибки driver, отказы и timeout прежних
browser-* сохранены. У fixture отключена автоматическая GitHub-аутентификация;
это не проверка GitHub-подключения или LAN PKI. Производительность целевого
сервера и p95 не измерялись. Полная A06/G4 и научные gates остаются открытыми.

Регрессия v1 на том же release wheel/VSIX: browser-v1 завершил восемь антенных
шагов после закрытия редактора, 42.133 s/750.86 MiB, page errors 0. Проверки
installed runtime/package contents и pip check прошли. Четыре исходные правки
владельца совпадают с HEAD. Следующий объём G4 — явный перенос/слияние правки
графа в личные файлы, объявленные данные мира/целей и bounded подготовка
снимков; произвольные функции остаются кодом. Агент и контейнерный lifecycle
не закрыты этим маршрутом.

Сводка — project-source-v2/acceptance.json: 44 различных installed app cases,
7 Node cases, два browser-маршрута, runtime/package/pip и документация PASS
в своих пределах. Три промежуточных venv удалены; wheel и неуспешные протоколы
сохранены. Для продолжения использовать только project-source-v2/release/venv
и installed-extensions-final. Известные handles завершены, Goal активна.

## Предыдущий срез: code-server внутри APS

`build/verification/app/g4/hosted-ide`: подготовленный личный runtime открывается
в пространстве «Код» через отдельный origin и HTTP/WebSocket gateway. Есть
одноразовый ticket, scope workspace/user/generation, живая проверка доступа,
отзыв по logout исходного сеанса, обновление без смены session ID и private
bootstrap расширения. Миграция 0013 добавила nullable parent_session_hash;
обычные SDK credentials остаются независимыми от browser logout.
HTTPS cookie APS использует __Host-prefix. Proxy не передаёт cookies/tokens
редактору; Unix socket закрепляется через O_PATH/O_NOFOLLOW, защищая от подмены
имени symlink. Для внутреннего CA расширение поддерживает APS_API_CA_FILE
с действующей TLS-проверкой; неверный CA отклоняется.

Настоящий code-server 4.145.2 внутри iframe сохранил полный main.py (открытый
приборный туториал), применил workflow.py и отправил антенный граф в прежнюю
очередь. Worker завершил все восемь шагов после закрытия браузера/IDE:
`browser-frame/report.json`, exit 0, 36.202 s/752.37 MiB, page errors 0.
Это TRUSTED_LOCAL_FIXTURE в одном local_check, не Podman/LAN PKI приёмка.
Первые ошибки CA/Workspace Trust/палитры и CSP вложенных фреймов сохранены
в предыдущих browser-* протоколах. HTTP/WS и исходные файлы реальные.

Новый websockets 17.4 установлен с hash из pip report; HTTPX 0.28.1 также
закреплён в app. Лицензии/план зависимостей — в hosted-ide. VSIX текущего
проверенного расширения — extension-ca; private CA работает через стандартный
HTTPS Agent, без отключения проверки сертификата. 6 Node checks прошли.
Текущий конечный consumer — hosted-ide/release. Суммарно 60 различных installed
app cases прошли (16 IDE/token, 21 auth/open-access, 23 workspace/MCP), а также
16 повторных случаев в private PostgreSQL harness; отдельные SQLite migration/
CLI fixtures не переназывать PostgreSQL-проверками. Конечный browser-final
прошёл exit 0: 38.360 s/715.80 MiB, восемь антенных шагов COMPLETE после закрытия
редактора. Снимок hosted-code.png показывает полноценный main.py/build_world
в настоящем code-server внутри APS. Package contents и pip check прошли,
четыре исходные правки владельца сохранены. Сводка — hosted-ide/acceptance.json.
Все handles завершены. Commit не создавался.

Автоматический workspace provisioner/idle/stop lifecycle launcher пока не
реализован: production читает только подготовленные controller records и
отказывает без attestation. Не выдавать gateway за контейнерную изоляцию.
Впереди также Pyright/debugpy, полноценный Git/выделение и project-code v2;
вся Goal, 45 ячеек и независимые научные gates остаются открытыми.

## Текущий приоритет: полный Python-проект и программа действий

Владелец уточнил: textarea PipelineDefinition не является IDE. Нужны настоящий
code-server внутри APS и код целого проекта с функциями мира/целей, сборкой
MissionProject, последовательностью MissionPlanner и свободным анализом.
Стандарт и выбранная граница разбора закреплены в `goal/PROJECT_CODE.md`,
TZ_FULL/F06, CONTRACTS/INTERFACES и A06; начатые v2 manifest/regions описаны выше,
их установленная поставка и маршрут через IDE ещё не приняты.
Сначала этот стандарт, затем полноценная IDE и проверки roundtrip; не выдавать
старый literal v1 или внешний IDE fixture за завершённую G4.

Открытый `tutorials/antenna/19_instruments.py` разделён на build_world,
build_goals, build_project, run_experiment, analyze_results. build_inputs
сохранён для совместимости. Массовая генерация — Python, без нового UI-мастера.
Результат после реорганизации совпал с собственным baseline целиком.
Это сравнение при прежнем установленном provider. После пересборки provider
численные данные/метрики тоже совпали; изменились только два поля
measurement_origin.observation_implementation — hash обновлённой поставки.
Оба полных результата и точные отличия сохраняются в project-code.
Новый provider wheel — `app/g4/project-code/provider/wheels`.

В конструкторе один блок «Программа действий» и две таблицы «Задания»/
«Источники»: поиск, фильтр, 50 строк, JSON, переход target_id → источник →
связанные задания. Правка строки использует прежнюю форму/новую версию мира.
Каталожные target-only компоненты скрыты с доски, но не удалены из данных;
наблюдаемый носитель/физические связи сохраняют узлы. Не создавать отдельный
обязательный блок каталога или по узлу на ObservationGoal.

Текущая поставка: `build/verification/app/g4/project-code/program/app`,
planner — `script-contract/planner-verified`, provider — `project-code/provider`.
Browser 1366×768 прошёл через очередь/worker (8 шагов), затем проверил таблицу
1000 заданий, переходы к одному источнику, редактирование/экспорт и сохранность
исходной версии/связей: 31.477 s, kernel peak 613.32 MiB, page errors 0.
Снимки — `project-code/program/browser/{goals-world,goals-table,program-sources,goal-details}.png`.
11 TS cases включают 10000 целей/источников; typecheck/build и документация
прошли. Это локальные синтетические/UI проверки, не P/S/D или 45 ячеек.

Все handles завершены. Следующая работа — hosted code-server и реализация
project-code v2 на стандартных службах; не терять прежний незавершённый MCP
объём ниже. Внешние Podman/GPU/Ollama/agent credentials не подтверждены.

## Последний запрос: LAN агенты и свежие скриншоты

Уточнение владельца добавлено в `goal/AGENT_ACCESS.md`: внешние Codex/Claude,
личная агентная сессия прямо в браузере APS и API локальной модели Ollama
в той же LAN, без облачного fallback. Согласованы TZ_FULL/F14, CURRENT/G4,
ARCHITECTURE, CONTRACTS, INTERFACES, DEPLOYMENT, TRACEABILITY и ACCEPTANCE.
Новые A27/A28 — NOT_RUN. Основная Goal не возобновлялась.

Свежая сборка/consumer — `build/verification/app/g4/lan-agent/app`.
Planner взят из `script-contract/planner-verified`, приборный provider —
`planner/antenna-instruments/provider`. Web manifest проверен при сборке.
Шесть настоящих Chromium screenshots 1366×768 находятся в `lan-agent/browser`:
world, instrument-inspector, pipeline, execution, code, knowledge. Галерея —
`lan-agent/gallery.html`, архив — `lan-agent/antenna-screenshots.zip`.
Browser → правка seed → новая ревизия → общая очередь → worker прошёл:
все восемь шагов COMPLETE, page errors 0, 24.601 s/591.08 MiB kernel peak.
Протокол и hashes — `lan-agent/receipt.json`. Это короткий синтетический случай,
не научная, GPU или целевая серверная приёмка. Все handles завершены.
Проверка документации прошла: 132 документа, 66 туториалов, 236 формул через
KaTeX 0.19.1; `git diff --check` чистый. Ни одна научная/предметная ячейка
за новые требования и скриншоты не закрыта.

## Незавершённый MCP-срез до паузы

В `app/g4/mcp` есть собственный checkout, baseline 13 installed cases,
15 source revision/receipt cases, 7 source MCP+HTTP regression cases,
отдельные partial-ACL и script-gate случаи. Последний `script-gate-third`
завершён exit 0: отсутствие контейнерного окружения даёт
LAUNCH_ENVIRONMENT_REQUIRED, обходного исполнения нет.
Миграция 0012 хранит configure/fork receipts в прежних drafts/branches;
MCP SDK 2.3.0 использует те же ProjectService/Workspaces/queue и токен
aps-mcp-v1 с повторной проверкой членства. Новые зависимости закреплены;
лицензии/hashes — `mcp/dependency-licenses.json`.

Официальный SDK-клиент по реальному локальному HTTP прочитал справку/туториалы,
создал ветвь и workspace; transcript — `mcp/agent/transcript.jsonl`.
Это ещё не полный подключённый Codex/Claude/Ollama маршрут A21. Пользовательская
кнопка подключения, панель агента и провайдерные сессии не реализованы.
`mcp/release` предшествует двум последним MCP tools apply_script/submit_script;
`lan-agent/app` уже включает их, но проверен пока браузером и source script-gate,
не полной installed MCP/PG регрессией. При возобновлении завершить эти проверки
и acceptance MCP; не выдавать partial SDK transcript за приёмку A21/A27/A28.
Частный fixture token в connection.json не публиковать; реальные provider keys
не настроены. Остальная G4, G2 isolation, G5–G7 и 45 ячеек остаются открытыми.

## Рабочая основа и ограничения

Начальный HEAD b6891db; владелец затем создал 6def7a2. Сохранность исходных
правок уже проверена относительно b6891db; текущие срезы фиксируют свой HEAD,
полный diff и карту импортов. Четыре исходные правки владельца не менять:
project-context.ts, project-context-view.tsx, context.test.ts и
`docs/app/architecture/REFERENCE.md`.

В src только planner/app; tests/scripts/docs разделены по владельцам.
App проверяется с установленным planner wheel, без src/planner в PYTHONPATH.
Все вычислительные проверки, сборки, импорты и поиски — последовательно через
`python3 scripts/local_check.py -- ...`: 1 GiB, swap 0, один CPU, 128 задач,
60 s; только туториалам разрешены 600 s. Каждый handle наблюдать до завершения.
В systemd PATH нет rg. Бинарник:
`/home/bullygen/.vscode/extensions/openai.chatgpt-26.1111.21308-linux-x64/bin/linux-x86_64/rg`,
с `--no-config --threads 1` и узкой областью поиска.

Не создавать второй command bus, физическую модель или сценарный исполнитель.
Не восстанавливать planner/scenarios. MSB/PipelineDefinition и общая очередь
остаются каноническими. Номинальный проход не закрывает научные gates.

## Проверенные предыдущие срезы

- `build/verification/app/g3/{forms,submission,fields}`: формы, реальные
  browser→revision→queue→worker, восстановление заявок/черновиков, operator без
  edit, RJSF prefixItems, полоса окон hide/pin/resize, Inter/границы/без звёздочек.
  Доска мира показывает компоненты, входы двойников, mounts/connections и
  отдельные L2/L3. Координаты layout не становятся физической геометрией.
  Все screenshots сохранены, включая пользовательский fields.png в
  `fields/browser-drawers-second`.
- `app/g4/source/acceptance.json`: LibCST literal PipelineDefinition,
  SourceMap/stable IDs, комментарии/ошибки/конфликты, CAS sidecar в той же
  ревизии (0009), source hash в RunManifest. sourceOrigin графической правки
  отделён от сохранённого состояния запуска.
- `planner/antenna-instruments/acceptance.json`: один динамический носитель,
  несколько явных приборов и их L4 моделей; один L3 без повторной симуляции.
  Открытый `tutorials/antenna/19_instruments.py`, отдельный provider wheel.
  92 различных installed planner случая, 19 app, 18 TS; browser-delivery
  21.339 s/570.62 MiB. Все восемь групп собственного legacy baseline совпали.
  Минимальный planner установлен отдельно без app/scientific extras.
  Механика поддерживает общую опорную точку/ось; иные mounts требуют модели.
  Учебная радиометрия не подтверждает общие часы/RF/коррелированный шум/дрейф;
  совместные ПВЗ/РСДБ L4 не переименованы в отдельные приборы.
- `app/g4/workspaces/acceptance.json`: личные Git-файлы, CAS версии, durable
  drafts, атомарные configure/submit, миграция 0010. Настоящий code-server
  4.145.2, расширение APS в VSIX, SecretStorage и project-scoped token 600 s.
  ide-receipt прошёл на installed wheel: 51.953 s/831.68 MiB; worker выполнил
  принятый граф после закрытия IDE. Browser-workspace: 25.927 s/540.14 MiB.
  23 installed случая, 16 private PG, три extension и 18 TS прошли.
  VSIX — `workspaces/extension-verified`; проверенный runtime — release/venv.
  Исторические ошибки взаимодействия и отказ guard при наложении проверок
  сохранены. Терминал IDE не является bounded job; RunScript ещё отсутствует.

## Текущий срез: queue → launcher → collector

Доказательства — `build/verification/app/g4/run-script/acceptance.json`.
Это необходимая предпосылка RunScript; сама операция ещё не зарегистрирована.
Начальный inventory: 6def7a2, 1154 Python-файла; финальный — 1157.
20 installed offline/staging baseline прошли до изменений.

Реализовано в app:
- ContainerExecutor/container_worker и `worker --executor podman
  --launcher-config ...`; прежние JobEnvelope, QueueStore, reservations,
  offline executor и collector. Точное совпадение image_ref manifest/policy.
- Отдельный claim для каждой generation; поздняя запись не портит новую.
  Подписи и identity проверяются; stop-before-start запрещает поздний старт.
- Stop proof сохраняется при освобождении reservation. Неизвестный stop
  удерживает ёмкость; generic process orphan recovery не трогает контейнеры.
- Cancel/CPU/wall/OOM control, восстановление потерянного SQL acknowledgement,
  ошибки recovery отдельных задач. Контейнерный job не понижается до connected.
- Kernel memory.peak не называется RSS. Неполный финальный CPU accounting
  запрещает автоматический resume; неизвестное время после reboot остаётся null.
  Recovery не обнуляет ранее израсходованный бюджет.
- Запрошенные disk_bytes/GPU и отличающийся BLAS thread profile отклоняются
  явно; эти возможности не объявлены реализованными.

Проверено на окончательном wheel:
- 48 launcher/bridge installed случаев, 15.754 s/116.44 MiB.
- 11 из них повторены на частном PostgreSQL, 20.242 s/183.33 MiB.
- 20 offline/staging regression, 28.993 s/264.33 MiB; 16 queue/resources,
  16.005 s/303.23 MiB. Всего 84 различных installed случая этого среза.
- Podman transport имитируется; queue/MSB/collector настоящие. Его синтетические
  counters не являются измерениями контейнера. Source integration правильно
  отклонена installed guard для OCI manifest; guard не ослаблялся.
- Ruff, runtime/RECORD, pip check, 628 файлов wheel, 129 документов,
  66 туториалов (структура), 236 формул KaTeX прошли. Туториалы не исполнялись.
- 477 исходных файлов planner и четыре правки владельца не изменены.
- Новый probe: Podman отсутствует, user mapping unshare получил EPERM.
  Реальный Podman actuator внутри local_check запрещён. Проверен его отказ
  до create intent без удержания reservation. Ни Docker, ни host browser
  для обхода ограничений не использовались.

Рабочий consumer для продолжения:
`build/verification/app/g4/run-script/bridge-release/venv`.
App wheel — соседний wheels; planner —
`build/verification/planner/antenna-instruments/delivery/wheels`.
Все handles завершены, активных проверок нет. Отчёт имеет статус PARTIAL.
Не удалять логи, CAS, snapshots и результаты, включая ошибочные попытки.

## Продолжение полной цели

Ближайший объём: зарегистрированный RunScript, immutable code bundle,
entrypoint/argv/разрешённое окружение, ArtifactRef входов, declared outputs и
schemas, seed, отдельный bounded executor. До предоставления arbitrary code
нужны обязательные требования изоляции в queue/pool admission: обычный
connected worker не должен принять такой код. Учитывать disk/log bounds,
недопустимость nested enqueue-wait и наследование контроля/бюджета.

Остаются реальная поставка/изоляция и installer/images, полное финальное
resource accounting, disk/GPU/checkpoint, foreign-runtime admission,
частичный ACL; hosted IDE lifecycle, graph/code/world diff/merge и origin/nonce
bridge; MCP и реальный агент; календарь edit/check/repair, GDS diagnostics,
resources/maps/orbits; 45 предметных ячеек и независимые научные gates.
Отсутствие rootless стенда не останавливает независимую разработку.

## Продолжение: контракт RunScript (в работе)

Срез `build/verification/app/g4/script-contract`, собственный checkout и
18 installed queue/resource baseline PASS. Добавлены executor у pool (0011),
проверка claim/диспетчера, стандартная декларация run_script в planner и
реализация MSB в app entry point aps.scripts. Core изменён только в
ports/operation, operations/contracts и runtime/pipelines: динамические
requirements и отдельный job; численных моделей не меняли.

Новые scripts/spec,bundle,operation,child,collection; code-ref и явные code
ArtifactRef, argv/APS_USER_* env, inputs/outputs/schema/seed, network=none,
monitored disk и capped logs. Collector повторяет проверку объявленных выходов.
Контекст изоляции приходит из launcher gate; обычный процессный путь отклонён.
Первый installed consumer (`script-contract/consumer`) прошёл восемь случаев:
настоящий child Python с installed planner и входом/выходом, pool/worker guards,
ошибка кода, schema mismatch, log overflow, symlink и запрет nested graph.
14.827 s/128.71 MiB; точные протоколы в scripts-first.log/XML.
Container attestation/transport в этих тестах имитируются, реального Podman нет.

После этого добавлены apply_script/submit_script HTTP/workspace; первые три
apply/ACL случая и 18 queue/resource regression прошли в source mode.
Затем добавлен явный список configuration.files: личные невыбранные файлы
не публикуются. Submit и VSIX ещё требуют проверки. Текущий consumer уже
не включает последние service/extension изменения.
Core wheel planner-final собран до Ruff import-order fixes; пересобрать для
окончательной поставки. Новый app entry point требует новый planner wheel,
версии пока development 0.1.0: не смешивать старые артефакты.
Дальше: проверить service/ACL/idempotency, подключить VSIX, собрать свежие wheels,
выполнить source/installed/PG/регрессию, обновить документацию и acceptance.
Сервисные installed cases: 12 PASS, 17.943 s/138.93 MiB, включая submit receipt
после последующих правок и явный выбор files. VSIX script-contract/extension
собран и установлен в private code-server extensions.
Browser первые попытки: timeout диалога; OOM; ошибочный environment export без
artifact_store (SOAP asset inventory отличался); поздний enqueue/timeout.
Все исходы сохранены. Полный browser-observed прошёл: 27.862 s/701.89 MiB,
queue после 19.1 s, IDE закрыта до worker, настоящий Python child получил 24.
Файлы вне files не опубликованы. Container transport/attestation — fixture.
В private User settings отключён auto instruction/prompt search, как требует
владелец. Это сняло длинные задержки. Исследовательские профилирования
и memory.jsonl сохранены; глобальные лимиты не менялись.
ProjectService для обычной операции повторно не создаёт MissionPlanner, если
список plugins тот же: использует catalogue JobManager, который всё равно
валидирует запрос/окружение. Изменения требуют связанных регрессионных тестов.
Последний полный браузер использовал script-contract/admission/venv и core
planner-verified. Документы после сборки обновлены, нужна финальная поставка.
Все предыдущие handles завершены; сейчас активных проверок нет.

## Итог script-contract и следующий шаг

`build/verification/app/g4/script-contract/acceptance.json` записан, PARTIAL.
Конечные артефакты: app release/wheels + release/venv; planner —
planner-verified/wheels; VSIX — extension-final. Для продолжения использовать
script-contract/release/venv, не старый bridge consumer.

135 различных installed app cases, 23 library cases, 13 повторов PostgreSQL,
18 TS/4 Node прошли. Minimal venv свежий, без app/FastAPI; 32 прежних контракта
библиотеки совпали. Проверены 637 app/479 planner файлов wheel, RECORD/runtime,
pip check, Ruff, TypeScript, 130 документов/66 туториалов (структура)/236 KaTeX.
Browser-final на конечных wheels: 28.616 s/729.44 MiB, output.value=24;
IDE закрыта до worker. Transport/attestation контейнера — fixture, не приёмка
изоляции. Все ошибки/timeout/OOM и профиль памяти сохранены.

Core изменён в трёх файлах интерфейса; численные исходники не изменены.
135 не включает повторные/source/PG проверки; матрица по-прежнему 0/45.
Все handles завершены, активных проверок нет. Commit не создавался.

Следующий независимый объём G4: MCP и реальный агентный маршрут, затем
hosted workspace/IDE bridge, Pyright/debugpy и остальные пункты CURRENT.
RunScript уже зарегистрирован; не начинать его заново. Открыты реальные
rootless images/installer/изоляция, hard disk/GPU/checkpoint, foreign runtime,
частичный ACL, G5 и все предметные/научные/целевые gates. Актуальные команды
и ограничения RunScript находятся в docs/app/architecture/SCRIPTS.md.
