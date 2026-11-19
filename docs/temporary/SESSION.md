# Текущая работа APS

19.11.2026. Goal активна; выполняется G2. Полная цель — `goal/TZ_FULL.md`.
Исходная линия G2 — `c5f72aed`; после паузы обнаружен новый HEAD
`a761f14`, включающий предыдущие изменения; полный ID — в машинном протоколе.
Новые незакоммиченные правки продолжают эту цель. Коммит завершения —
только после итоговых проверок всей цели.
Три полных пространства, RunScript, MCP и rootless-поставка пока отсутствуют;
первый маршрут конструктора G3 реализован. Матрица 0/45; T/P/S/D не смешиваются.

## Приоритет следующего продолжения

Владелец спросил о длительности и позднем использовании готовых компонентов.
Серверный G2 затянулся до появления короткого сквозного UI-маршрута.
Существующие HTTP contracts проектов/ревизий/каталога/jobs уже позволяют
независимый старт G3 (CURRENT допускает его после закрепления контрактов).
Следующий рабочий срез: React/Vite, React Flow и Dockview в `src/app/web`;
редактирование существующего PipelineDefinition → ревизия через API →
общая очередь → чтение результата. Сначала совместимость закреплённых
версий/лицензий и этот маршрут, затем расширение пространств.
Не продолжать подряд всю низкоуровневую инфраструктуру до первого UI.
Открытые launcher/изоляция/installer и T/P/S/D сохраняются в приёмке;
G2 целиком не объявлен законченным.

### G3: выполняемый короткий маршрут

Создан `src/app/web`: React 19.3.1, React Flow 13.0.2, Dockview/core +
React bindings 8.9.1, TanStack Query 5.108.1, RJSF/Ajv 6.11.1, Vite 8.3.8,
TypeScript 7.0.2. Версии и integrity закреплены package-lock; отдельный
Node v26.13.1 скачан с официального сайта и проверен по SHA-256 (toolchain.json).
Системный Node 18 не менялся. Новый scripts/app/check_web.py соблюдает guard,
строит assets, dependency inventory/NOTICE и manifest хэшей исходников.
App builder отвергает устаревшие assets; planner остаётся внешним wheel.

Новый `/workbench/` предоставляет проекты/ветви, палитру контрактов, граф,
инспектор, сохранение ревизии и очередь. Код использует текущие HTTP endpoints
и MSB PipelineDefinition. Исходный интерфейс пока остаётся на `/`.
Известные ограничения: ещё нет трёх полных пространств, Git-статей, IDE,
типизированных портов/проверки всех связей в UI и полного управления jobs.
Произвольный Python не превращается в граф. Матрица 0/45 и P/S/D открыты.

Протоколы — `build/verification/app/g3/route`. Последний app wheel —
`delivery/wheels`, установлен в consumer/venv; core wheel из test-split
не пересобирался. Assets имеют NOTICE и inventory 69 установленных npm packages.
Два TS-теста и 11 прежних HTTP/security/package случаев прошли, последние
за 51.466 s/358.79 MiB в guard. Проверки wheel contents/runtime прошли отдельно.

Browser-delivery завершился exit 0: реальные Chromium, HTTP с cookie/CSRF,
fork, MSB configure, PipelineDefinition, общая очередь, отдельный worker,
результат value=4, отказ второму пользователю 404 и восстановление черновика.
Проверены видимость обоих узлов и отсутствие console/page errors.
Служба 21.772 s, kernel memory.peak 511.43 MiB; это один локальный fixture,
не p95/нагрузочный или научный gate. Снимки — browser-delivery/result.png
и workbench.png, сохранённый project/CAS/journal — browser-delivery/data.

Первые ошибки сохранены: select label, fixture-worker в thread, неоднозначный
селектор. Browser-third дошёл до результата, но teardown завис до guard timeout;
его внутренний report PASS не считается успешным завершением. После исправления
остановки группы fixture браузерные прогоны fourth/final/delivery завершились.
Последний wheel улучшил fitView и компактный вывод результата. Активных
проверочных процессов нет. Следующий срез — расширение G3 (предметные формы,
типизированные связи, Knowledge/Git), без возврата ко всей инфраструктуре G2
до появления этих возможностей. Ограничения текущего UI перечислены в
docs/app/architecture/WORKBENCH.md, включая неподтверждённый submit после закрытия
вкладки и ещё не реализованные Python roundtrip/IDE.

Итог этого среза — route/acceptance.json. Повторный `npm ci` по lock-файлу
прошёл (69 packages, 3.127 s, 369.92 MiB); проверены 16 документов app.
Consumer/current-artifacts.json указывает актуальные app/planner wheels.
Промежуточные G3 app wheels и прежний G2 launcher venv удалены после проверки;
их receipts/logs, итоговый app wheel и независимый planner wheel сохранены.

### G3: «Знания» и Git-статьи

Добавлены docs_sync (Git CLI/service/HTTP/sync worker), Alembic 0008 и
Milkdown/Crepe 7.23.0. Knowledge использует общий проект, каталог контрактов,
поиск, Markdown/GFM и KaTeX MathML; операция переносится в тот же граф.
Generated contract не редактируется, смена digest требует проверки статьи.
SQL-черновик сохраняется до Git; ref CAS и prepared commit восстанавливают
потерянный SQL acknowledgement. Sync outbox — в прежней Database. Обычный
push идёт в aps-docs/<project>; force/hook bypass нет. API не получает remote
URL/credentials. Нужны полный read scope и отдельно docs.edit для записи.
Частичным читателям не выдаются статьи/events; draft закрыт другим участникам.

Протоколы — build/verification/app/g3/knowledge. Финальный wheel — final/wheels,
установлен в consumer/venv; planner прежний из test-split. 14 installed cases
(документы + events) и 8 private PostgreSQL cases прошли. Native Git tests:
push, receive hook, outage/divergence, idempotency, crash после ref update,
черновик и смена контракта. Копия раннего G3 проекта перешла 0007→0008:
HTTP result идентичен, 25 предметных файлов не изменились.

Browser-users прошёл Milkdown → Git → sync worker → remote confirmation,
MathML, HTML/URL rejection, конфликт двух разных авторов, private draft 404
и переход в граф. Terminal exit 0: 25.143 s, kernel peak 502.45 MiB.
Это локальный функциональный fixture, не серверный/performance/science gate.
Исправлены Crepe Latex/CodeMirror dependency, data-font inline, textarea labels
и KaTeX HTML inline styles. MathML — штатный режим KaTeX; assetsInlineLimit=0;
CSP не ослаблена. Исходные ошибки сохранены. Npm cold install остановлен
штатным 60 s guard; после terminal завершения cache resume прошёл за 5.231 s.

Открыты импорт/получение внешней книги, GitHub PR/credential deployment,
per-article ACL, вся предметная база знаний/виджеты; typed graph/forms, IDE,
MCP и последующие G4–G7. Native Git remote проверен локально, не на GitHub
или целевом сервере. Полная Goal и 0/45 ячеек сохраняются. Следующий шаг —
типизированные связи и предметные формы G3. Активных проверочных процессов нет.

Итог — knowledge/acceptance.json; повторный graph route прошёл. `npm ci`
восстановил 320 packages по lock за 6.124 s/620.46 MiB. Package/runtime/docs/lint
проверки прошли. Промежуточные knowledge wheels и прежний route consumer venv
удалены; финальные wheel, receipts и уникальные данные/ошибки сохранены.
Для дальнейших проверок использовать knowledge/consumer/venv, а не удалённый
route/consumer/venv. App PROGRESS сжат до текущего состояния и ссылок на протоколы.

### G3: метаданные типов и связей — следующий незавершённый срез

Владелец уточнил общую синхронизацию трёх пространств и состав «Знаний».
Цель включает общий project/branch/revision/selection, live updates после
проверки, planner API/руководства/полные исходники туториалов в Knowledge.
Исходная техническая документация остаётся в docs/planner; документация
приложения — в docs/app. Сейчас библиотечная книга/туториалы ещё не встроены
в новое пространство; IDE/graph-code roundtrip также не подключены.

Начата серверная подготовка форм и typed edges: catalogue/manifest.py
экспортирует Annotated constraints, required/defaults, nested refs, descriptions,
configurable flags и type-specific formats. Новый catalogue/http.py даёт
runtime-catalogue и connections/check. Structural checker различает
COMPATIBLE/INCOMPATIBLE/UNKNOWN по типам/наследованию, формату, cardinality,
unit/frame/time scale; ничего не преобразует и не выполняет модели.
Foreign manifest читается без provider import. UI эти endpoints пока не использует.

Протоколы — build/verification/app/g3/typed. 19 source и 19 installed cases
(новые metadata/HTTP и прежние environments) прошли. App wheel/consumer —
typed/consumer; planner прежний внешний wheel test-split. Package contents
и app documentation проверены. UI формы/typed handles, environment selector
и budget editor ещё нужно подключить; никакие новые 45 ячейки не закрыты.

Использовать существующие InputForm schemas: planner.runtime.input_forms и
planner.operations.workflow.Configure, без расширения whitelist ради UI.
В catalogue configuration_types только 7 корневых видов; предметные формы
публикуют полноценные schemas (в том числе experiment_system) и создают их.
Для RJSF нужен штатный Ajv precompiled путь при строгой CSP, включая anyOf/
oneOf/refs; не включать unsafe-eval и не создавать второй validator.
Рабочий Python последнего среза — typed/consumer/venv. Полная Goal активна.

## Разделение тестов и проверок — завершённый срез

По указанию владельца tests/planner и scripts/planner проверяют библиотеку,
tests/app и scripts/app — приложение. Общие механизмы находятся в scripts/checks;
local_check сохраняет прежние пределы. App импортирует установленный wheel
planner; checkout/editable и выбор другой тестовой группы явно отклоняются.
Связи между тестовыми деревьями отсутствуют. Нужные фикстуры принадлежат
соответствующей группе и не входят в runtime wheel. Два root pytest-конфига
и явные paths исключают неявный collection по absolute cwd с [Work].

Собственная collection до переноса — 4694 случая. После разделения и удаления
случайной зависимости физических cancellation fixtures от app: planner 4179,
app 515. Полные последовательные прогоны из wheel завершены: 4179/4179 и
515/515, без пропусков и неожиданных node IDs. Exact coverage учитывает
сохранённые исходы и явные повторные проверки; данные G1 не заменяют эти результаты.
Максимум memory.peak групп: planner 364.71 MiB, app 404.03 MiB.

Протоколы находятся в build/verification/test-split:
- before, migration-map.json, script-map.json, original-test-hashes.json;
- collection-preservation-final.json: все случаи сохранены, изменился один
  параметр-ID, содержащий перенесённый путь скрипта;
- test-body-audit.json: сравнение 2278 функций/классов после нормализации
  импортов/путей. Позднейшие адаптации app fixtures и бюджетной проверки
  перечислены ниже и подтверждены отдельными повторными запусками;
- planner-coverage.json и app-coverage.json: полное наблюдаемое покрытие;
- postgres/tests.xml: 15 проверок через новую app-команду в private PostgreSQL;
- minimal.json: новый чистый venv с core без app/HTTP/scientific extras;
- isolation-negative.json: app отвергает src/planner и чужой scope;
- package/runtime/documentation/example протоколы — отдельны для владельцев.

При переносе восстановлены пропущенный session fixture, импортируемые pytest
fixtures и их транзитивные re-exports. Устаревший bootstrap=True удалён только
из создания тестовых неадминистраторов: роли и auth-ограничение сохранены.
Полный app-прогон также выявил дефекты нового staging: принудительная остановка
теперь сохраняет причину; бюджет running процесса обслуживает ProcessMonitor;
preparation time вынесен из закрытого resource_usage в отдельные метаданные receipt.
Не ослаблялись проверки planner или научные утверждения. Ошибки и rerun XML сохранены.

Planner wheel: test-split/planner-consumer/wheels. Последний app wheel:
test-split/app-budget-fix/wheels; он установлен в app-consumer. Его обновление
относительно первоначального app wheel записано в app-consumer/current-artifacts.json.
Полные test consumers используют научные зависимости .venv через .pth;
минимальная установка проверена отдельно через pip. Временные оригиналы тестов
и overlays удалены после проверки сохранности; карты и hashes оставлены.

Во время работы HEAD изменился с a761f14 на пользовательский 8d4cc4a,
включающий первоначальный перенос. Агент новых commits не создавал.
Финальные исправления и инструкции остаются рабочими изменениями.
Полная Goal остаётся активной; G2–G7 и научные/целевые gates этим не закрыты.
Активных проверочных процессов нет.

## Launcher — текущий срез G2

`aps-launcher` теперь принимает signed start/inspect/stop. Личный SQLite ledger
сохраняет nonce, generation, immutable identity и container ID. Per-job flock
сериализует разные процессы. До start сохраняется intent; потерянный ответ
не разрешает повтор start. Следующая generation требует stop proof.
В контейнере stdlib entrypoint ждёт read-only gate: namespaces, PID identity,
CPU/RAM/swap/PID hard limits и capabilities проверяются до исполнения MSB.
Ответ связан отдельной HMAC-подписью с исходным nonce. Это transport ledger,
не новая очередь. Общий supervisor/collector пока не использует этот режим.

Собственные протоколы — `build/verification/app/g2/launcher`:
source-final.xml — 35/35; installed-tests.xml — 36/36 с package boundary;
новый app wheel — consumer/wheels, planner — прежний внешний wheel test-split.
Проверки runtime, упаковки и CLI прошли. Исходный namespace diagnostic failure
сохранён в transport-tests.xml, обработчик исправлен; tests не ослаблены.
Транспортные сбои проверены имитацией Podman; реальные контейнеры не запускались.
Installed test cgroup peak — 53.49 MiB; это память проверки, не job/server benchmark.

Свежий host-preflight.json: Podman отсутствует в PATH; generic unshare probe
получил EPERM при записи uid_map. Это не Podman-specific namespace probe.
Actuator блокирует Podman внутри local_check, чтобы не выйти в другую scope.
Дальше: связать signed client/launcher с текущим worker, fencing/heartbeat,
collector и release reservation; поставка образа и service transport;
на авторизованном стенде проверить реальные kernel gates, kill/recovery.
Disk/GPU, foreign-runtime admission, installer и G3–G7 остаются открытыми.
Полная Goal активна, матрица 0/45. Активных проверочных процессов нет.

## Staging перед launcher

ClaimKeeper продлевает lease во время staging/collection, контролируемое
чтение/copy проверяет pause/cancel между блоками, staging wall time сохраняется
в usage. 13 начальных проверок и шесть PostgreSQL случаев прошли в g2/staging.
Signed launcher-plan остаётся dry-run с HMAC/TTL, profile/image/volume allowlist
и фиксированным Podman argv; он сам контейнер не запускает. Дальнейший
actuator и текущая граница его проверки описаны выше.

## Ресурсные reservations — текущий срез

Alembic 0007, ResourceStore и тот же QueueStore: атомарный claim резервирует
CPU/RAM/max_jobs общего пула для worker/trainer; квоты user/project действуют
во всех пулах. Индекс ресурсов связан с исходным hash JobEnvelope. Заведомо
невозможный новый бюджет отклоняется до записи run directory. Занятые ресурсы,
неподходящее окружение, отсутствие индекса и незавершённая предыдущая попытка
дают WAITING_RESOURCE с причиной; события используют прежний outbox.

Reservation сохраняется при expiry, COMPLETE и раннем resume. Только
подтверждённая остановка дерева процессов или отсутствие старта освобождает
его. Поздний release не меняет новую generation. Неизвестный stop удерживает
ресурсы; local recovery проверяет pool, host boot, PID namespace и attempt. Истёкший claim
до Popen сохраняется PAUSED после stop proof. RunManifest/execution receipt
содержат исходное выделение и revision пула; текущий released_at хранится
отдельно. Активировать пул поверх старых attempts без stop proof нельзя.

CLI: resources, resource-pool, resource-quota, resources-index (dry-run/apply),
resource-recover и worker --pool. Admin HTTP имеет роль/CSRF/revision guards;
права обычных токенов не расширяются. Настройки не меняют принятый бюджет.
База без пулов сохраняет legacy режим, не подтверждающий общие серверные квоты.

Протоколы — build/verification/app/g2/resources:
- source-final.xml: 20 проверок ресурсов/событий; lifecycle-final.xml: семь
  случаев supervisor, admission, HTTP и recovery; admission.xml: четыре
  случая раннего отказа и прежнего project HTTP.
- postgres-final/tests.xml: 14; postgres-additional/tests.xml: ещё два новых
  случая. Это private PostgreSQL в той же cgroup, без целевого стенда.
- installed-release.xml: 22/22 из wheel; отдельный offline process, resource
  migration, quota/CSRF, release и события. cli.json: установленный CLI.
- regression.xml: 28 прежних offline/JobEnvelope/project HTTP проверок.
  Из первого worker-initial.xml десять прежних test_jobs прошли, включая
  остановку native setsid ребёнка и сохранение постороннего процесса.
- Сохранены первые сбои HTTP 400 вместо 409 и RuntimeBudget re-export после
  автоисправления Ruff. Исправлены, включая явный __all__; финальные проверки
  зелёные. Наборы пересекаются, их числа не складывать как уникальные требования.

Последние wheel — resources/release-consumer/wheels; состав, runtime и pip check
проверены. Ядро не менялось и переиспользовано; consumer использует прежние
scientific dependencies через .pth, не является чистой установкой всех extras.
Устаревший промежуточный consumer этого среза удалён. process-release-evidence содержит
полный fixture-проект с CAS/journal, execution receipt и SQL stop/reservation
record. Малый job: wall 1.893 s, CPU 1.59 s, sampled RSS 148279296 bytes;
peak всей installed cgroup 245.77 MiB. Это не серверная/scientific/GPU приёмка.
Сводка — resources/acceptance.json; карта файлов/импортов — resources/final-checkout.

Открыты: disk/GPU reservations, проверенный инвентарь хоста, hard limits,
подписанный launcher, foreign-runtime admission, checkpoint transfer. Долгий
staging пока может исчерпать lease и безопасно перейти в PAUSED; нужен
heartbeat/control во время подготовки входов перед приёмкой больших jobs.
G2 и A20 целиком не закрыты; новые клиентские ячейки по-прежнему 0/45.


Проверка чужого PID namespace на PostgreSQL: resources/postgres-namespace/tests.xml, 1/1;
это дополнительный вариант прежнего recovery case, не новый уникальный маршрут.

## Отдельный job — текущий срез

`jobs.bundle`, `offline_executor`, `offline_process` и `output_collector`
добавляют подготовку объявленных CAS-входов, личный ProjectStore, выполнение
без SQL и проверенную публикацию. `aps worker --executor offline-process`
использует существующий supervisor и требует установленных core/app wheels.
Вычисление и публикация переиспользуют общие MSB invocation/output merge;
новой очереди или сценарного исполнителя нет. Runtime строго сверяется с
заявкой. Вложенные external/admin запрещены. В bundle нет claim credentials.

Collector работает после остановки дерева процессов, проверяет generation,
схемы, journal/outputs/hash, защищает опубликованные версии и применяет
прежний атомарный commit. Потеря queue acknowledgement восстанавливается
без расчёта. Reconciliation теперь проверяет также ArtifactRef внутри
RunManifest.provenance; повреждённое evidence не подтверждается как успех.

Это доверенный локальный процессный режим, не изоляция вредоносного Python.
CAS-входы копируются в private store, чтобы сохранить файловый API providers;
их копии расходуют диск. Свободные host/files пути не переносятся. Следующая
попытка получает прежние wall time/simulator counters, но checkpoint ещё
не переносится: операция повторяется с остатком бюджета. Подписанный
Podman launcher, сеть/mount/cgroup-изоляция, resource leases и admission
чужой среды остаются обязательной работой. Не отмечать G2 завершённым.

Протоколы — `build/verification/app/g2/offline`: functional-final.xml —
24 проверки (13 offline + 11 прежних JobEnvelope), postgres/tests.xml —
13 offline на локальном PostgreSQL, regression.xml — 34 прежних publication/
recovery/QueueStore. После добавления проверки provenance evidence прошли
26 проверок recovery-evidence.xml. Первоначальный сбой expired-budget
сохранён в functional.xml; исправлен явной проверкой control до MSB dispatch.
installed-final.xml — 14/14 из wheel, включая отдельный процесс с Python -I
и проверку отсутствия SQL-модулей/серверных credentials. Новый evidence case
прошёл также на PostgreSQL: postgres-evidence/tests.xml — 1/1.

Последняя поставка — offline/final-consumer/wheels; состав обоих wheel,
установленный runtime и pip check проверены. Core wheel переиспользован
без изменения вычислительного кода. Consumer использует научные зависимости
из .venv через .pth: это не новый чистый dependency install. Предыдущий
consumer этого среза удалён; протоколы и process evidence сохранены.

process-final-evidence содержит запрос, snapshot, manifest, receipt, логи
и измерения отдельного установленного job. Для маленького fixture-графа:
wall 1.864 s, CPU 1.58 s, sampled peak RSS 148041728 bytes; весь установленный
набор имел cgroup peak 255.24 MiB. Это локальная техническая проба, не
performance целевого сервера и не научная/GPU приёмка. Сводка — acceptance.json.
Проверены 116 документов, индекс 65 tutorials и 236 формул KaTeX;
новые справочные страницы находятся только в docs/app. Карта исходников
и импортов этого среза — offline/final-checkout, это наблюдение после правок.

## Уже выполненные части G2

- Общая Database/Alembic 0001–0006, QueueStore SQLite/PostgreSQL, lease/fencing,
  immutable JobEnvelope/CAS и атомарный RunManifest; прежний worker сохранён.
- ProjectService: версии MSB snapshots, защищённая main, личные ветви/fork,
  drafts/conflicts, membership и права по JSON pointers. Submit/read jobs
  пока требуют полного чтения снимка. Output store не заменяет входы ветвей.
  Регистрация управляемого проекта закрывает старый HTTP, включая сбой create.
- HTTP /api/v1 и RemotePlanner с optional httpx: immutable submit, receipts,
  status/wait/control/logs/result/events, optimistic version, scoped tokens.
  Queue outbox и monotonic project cursor/SSE; credentials проверяются снова.
  Нельзя вложенно submit/resume/wait внутри bounded job. Локальный API независим.
- AuthStore в общей Database: стабильные user IDs, soft delete/revoke,
  session key для API/CLI/migration. auth-migrate имеет backup/dry-run и
  reconciliation. Project token: scopes/audience/expiry, отзыв при membership.
  Cookie/IDE origin policy, полная проверка прав производных данных ещё впереди.
- Каталоги окружений: immutable manifest + versioned enabled/label pointers,
  admin approval, scoped GET, metadata без импорта неизвестных API providers.
  CLI environment-export требует installed wheels; --allow-checkout только dev.
  Pin окружения хранится в JobEnvelope/RunManifest. Сейчас admission требует
  того же runtime, что coordinator: чужой JSON catalogue ещё не даёт чужой executor.

Прежние протоколы в build/verification/app/g2: resume/acceptance.json,
identity/acceptance.json, remote/acceptance.json, catalogue/acceptance.json.
Их числа относятся к тем срезам и не считаются повторной проверкой после
последующих изменений. Подробности текущего поведения — в docs/app/architecture
и docs/app/deployment; API клиента — docs/planner/architecture/REMOTE.md.

## Документация и исходная линия

По указанию владельца библиотечное руководство, API, примеры и прежние
материалы перенесены в docs/planner; приложение — docs/app; рабочие записи —
docs/temporary. Общий вход docs/README.md, прогресс docs/app/PROGRESS.md.
Старый docs/TZ_FULL.md удалён владельцем и не восстановлен. Полная текущая
постановка остаётся docs/temporary/goal/TZ_FULL.md.

build/verification/docs-split/acceptance.json фиксирует сохранение 282 блоков
кода, 151 runnable-примера (150 planner, 1 app), 65 tutorial-программ,
28 оригинальных источников. Проверены 236 формул KaTeX, ссылки, 43 связанных
теста, четыре установленных примера и отдельно изменившийся visits tutorial.
Все программы/примеры заново при переносе документации не исполнялись.

G0/G1 — build/verification/app/g0 и g1/acceptance.json: собственные baseline,
4585 тестов, 65 туториалов, 151 Markdown-пример, восемь численных сравнений,
чистый минимальный venv и пять независимых provider wheels. Это исторический
срез, не повтор после серверных изменений. Исходная линия G2 с c5f72aed
содержит 11 собственных проверок и карту 937 Python-файлов (g2/resume).

В src только planner и app; core не импортирует приложение. MissionPlanner,
локальные MSB/physics/storage/replay остаются в planner. Короткие MSB type IDs,
внешние L1–L5 и численные модели сохранены. Import shim старого пакета отсутствует;
старые проекты мигрируются на копии, прежние provider wheels пересобираются.
Сценарный runtime не восстанавливать. Номинальный L4 не является научной приёмкой.

## Следующее продолжение и внешняя граница

Продолжать G2 по CURRENT: отделить admission чужой среды от API, реализовать
подписанный launcher с allowlist image/volume/resources и resource leases;
довести checkpoint/resume, права производных данных и deployment boundaries.
Затем G3–G7: React/Vite, React Flow/Dockview/RJSF/Milkdown; code-server,
LibCST/RunScript/MCP; календарь и предметные виды; девять направлений и поставка.
Не подменять полноценную реализацию одним успешным fixture-графом.

Локальный doctor пока предварительный. catalogue/host-preflight-final.json:
Podman отсутствует в PATH; generic unshare uid_map probe — Operation not
permitted; newuidmap/newgidmap, subids, cgroup v2 и user systemd обнаружены.
Podman-specific mapping и container hard-limit probes не выполнялись.
Это не доказательство невозможности корректного Podman. Для продолжения
нужны установка/обнаружение Podman без sudo и его реальные rootless probes;
host policy не менять обходным путём. Целевой стенд/GPU пока не принят.

Все вычислительные проверки и поиски последовательны через local_check:
1 GiB RAM, swap 0, 1 CPU, 128 tasks, 60 s; 600 s только для tutorials.
Не считать старые логи или графики новым результатом. Все 45 клиентских
ячеек и отдельные научные T/P/S/D остаются в своих матрицах; цель активна.
