# Текущая работа APS

19.11.2026. Goal активна; выполняется G2. Полная цель — `goal/TZ_FULL.md`.
Исходная линия G2 — `c5f72aed`; после паузы обнаружен новый HEAD
`a761f14`, включающий предыдущие изменения; полный ID — в машинном протоколе.
Новые незакоммиченные правки продолжают эту цель. Коммит завершения —
только после итоговых проверок всей цели.
Новые три пространства, RunScript, MCP и rootless-поставка
пока отсутствуют. Матрица направлений: 0/45; T/P/S/D не смешиваются.

Функциональные проверки текущего среза завершены; активных вычислительных
процессов нет. Последняя установленная поставка указана в разделе ресурсов.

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
