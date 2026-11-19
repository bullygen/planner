# Текущая работа APS

19.11.2026. Goal активна; выполняется G2. Полная цель — `goal/TZ_FULL.md`.
Базовый commit `c5f72aed`; незакоммиченные изменения принадлежат продолжению
этой цели. Коммит завершения — только после итоговых проверок всей цели.
Новые три пространства, RunScript, MCP и rootless-поставка
пока отсутствуют. Матрица направлений: 0/45; T/P/S/D не смешиваются.

Все проверки завершены; активных проверочных процессов нет.

## Каталоги окружений — текущая работа

`aps_app.catalogue` и Alembic 0006: неизменяемые manifest snapshots,
версионированные enabled/label указатели, admin approval и scoped GET.
Экспорт включает общие контракты операций, зарегистрированные/вложенные
типы, presentation schemas, field help и публичные EngineSpec поля.
Неизвестные units/frame/time scale остаются null. Параметр presentation
добавлен в конец OperationDescriptor для сохранения позиционного API;
пустое значение не меняет прежний describe-контракт.

CLI `environment-export` по умолчанию требует установленные core/app wheels.
Явный --allow-checkout даёт только dev manifest; image_ref требует OCI digest
и installed delivery. API чтения JSON не импортирует модуль из manifest.
Формы описываются presentation metadata, а проверку сохраняют MSB/provider.

Submit принимает optional environment={id,revision}. Pin сохраняется в
JobEnvelope как ArtifactRef + digest и проверяется перед worker dispatch;
RunManifest сохраняет исходную привязку. Update/disable указателя не меняет
уже принятую заявку. Другой runtime отклоняется, не используется молча.
ВАЖНО: это ещё НЕ полный отдельный environment execution: JobManager
сейчас нормализует запрос в своей среде. API может читать чужой каталог,
но admission и исполнение чужой среды должны перейти в изолированный
worker/job bundle. Эту оставшуюся работу нельзя заменить проверкой совпадения.

Протоколы — `build/verification/app/g2/catalogue`: functional.xml — 24
проверки каталога/контрактов; postgres/tests.xml — 6 на PostgreSQL;
installed-final.xml — 6 из wheel, включая worker и отказ после изменения
runtime catalogue. Последние wheel — catalogue/consumer/wheels. Export CLI,
состав wheel и установленный runtime проверены. Регрессия завершена:
regression.xml — 17/17. Сводка — catalogue/acceptance.json. Экспорт из
установленных wheel содержит 46 типов и 99 операций. Это метаданные,
не 99 научно принятых вычислительных маршрутов.

`deploy/aps-doctor.sh` сейчас выполняет только предварительные проверки.
Локальный протокол: Podman не найден; generic unshare uid_map probe вернул
Operation not permitted. newuidmap/newgidmap, subordinate ranges, cgroup v2
и user systemd обнаружены. Podman-specific mapping, hard-limit/container
пробы НЕ выполнены. Это точные локальные наблюдения, не доказательство,
что корректно установленный Podman не сможет работать. Настройки хоста
не менялись. До полного doctor/launcher нельзя объявлять rootless поставку.

Активных проверочных процессов нет. Полная цель и G2 остаются открытыми.

## Текущий срез G2: remote SDK и события заданий

Реализованы `planner.client.RemotePlanner` и JobHandle: submit, status/wait,
pause/resume/cancel, ограниченные byte-страницы logs, result_ref/result,
чтение ревизий и событий. Extra remote подключает httpx; import planner
и локальный MissionPlanner не требуют HTTP или app. Произвольные скрипты
пока не принимаются: зарегистрированного RunScript ещё нет.

Alembic 0005 добавляет версии состояния, receipts управляющих команд и
outbox. QueueStore сохраняет уведомление атомарно со сменой состояния;
доставка в project_events атомарна с удалением outbox-записи. Worker не
захватывает project SQL lock, удерживая job row lock. События содержат
run/revision/status/version, без больших progress/предметных данных.
SSE возобновляется по cursor и проверяет credentials на каждом опросе.
Ограниченный читатель не получает job events. Progress читается через GET.

Управляет автор job либо owner проекта, с run и полным чтением снимка.
Expected version защищает от устаревшей команды; Idempotency-Key возвращает
прежний receipt без изменения более поздней попытки. Подтверждения submit
и control можно найти после разрыва связи. SDK фиксирует JSON до отправки,
не меняет исходную ревизию, не отменяет job по таймауту ожидания и не
позволяет случайное вложенное блокирующее ожидание очереди внутри job.
Логи читаются через openat без следования symlinks, страницами до 64 KiB.

Протоколы — `build/verification/app/g2/remote`:
Машинная сводка — `remote/acceptance.json`, статус всего G2 — IN_PROGRESS.

- `postgres/tests.xml`: 15/15 QueueStore/job-events на PostgreSQL в локальной
  cgroup, пик 348.78 MiB; state versions, rollback outbox, права/ownership,
  fencing и отдельный worker. SQLite: `queue-initial.xml` — 15/15.
- `client-final.xml`: 5/5 клиентских случаев, включая настоящий loopback HTTP,
  одновременные browser/SDK от разных пользователей, потерянные ответы,
  запрет чужой отмены, реальный worker и отзыв открытого SSE.
- `regression.xml`: 36/36 прежних publication/recovery/JobEnvelope проверок.
- `installed.xml`: 11/11 SDK/job-events из wheel без checkout src,
  пик 282.80 MiB. `installed-runtime.log`, `package-contents.json`,
  `pip-check.log` подтверждают состав, места импорта и зависимости.
- `minimal.json`: новый чистый venv с core без app, HTTP и scientific extras;
  API/хранение/replay и ошибка отсутствующей remote dependency проверены.
  После явной установки extra — `minimal-remote.json`: клиент без app/
  scientific extras; HTTP MockTransport отдельно от реальной сетевой проверки.
- Последние wheel: `remote/consumer/wheels`. Полный consumer переиспользует
  научные зависимости `.venv` через `.pth`; минимальный venv установлен
  отдельно через pip с сохранёнными constraints.

Обновлены `docs/planner/architecture/REMOTE.md` и серверный PROJECTS.
Это технический короткий срез, не принятие A08/A19/A23 целиком и не наука.

## Последнее указание владельца: разделить документацию

19.11.2026 библиотечное руководство перенесено в `docs/planner`, серверное —
в `docs/app`. Общий вход — `docs/README.md`; прогресс — `docs/app/PROGRESS.md`.
AGENTS и рабочие правила обновлены. Исходные программы остались в tutorials;
их индекс теперь `docs/planner/TUTORIALS.md`. Удалённый владельцем старый
указатель ТЗ не восстанавливался; каноническое ТЗ остаётся в goal/TZ_FULL.md.

Протоколы — `build/verification/docs-split`: карта переноса, сохранность
282 прежних блоков кода, всех 151 runnable-примеров (150 planner, 1 app),
оригиналов источников и исполняемого AST ядра. Перенесены навигация,
контекстные ссылки UI и пути проверки/упаковки. L1–L5, физика, API и
девять страниц композиций сохранены внутри planner. Новые app/PROGRESS,
права, аккаунты и серверные инструкции не входят в руководство planner.
Бюджет локальной библиотеки отделён от политики/наблюдения сервера.
Сводка — `docs-split/acceptance.json`. Туториал с изменившейся ссылкой
evidence_refs выполнен отдельно (`visits-tutorial.log`); логика всех 65
программ сверена с HEAD с учётом переноса документационных ссылок.

Прошли 43 связанные проверки, четыре примера из установленного пакета,
проверка ссылок/индекса 65 туториалов и 236 формул KaTeX. Все 151 примеров
и 65 программ заново не исполнялись: сохранность кода проверена отдельно.
Оба wheel пересобраны в `docs-split/consumer/wheels`; runtime и состав
проверены для того среза. Тогда изменения core были ограничены
документационными строками/комментариями; исполняемое AST совпало с G1.

## Принятая исходная линия

G0/G1 выполнены раньше, их машинные протоколы сохранены в
`build/verification/app/g0` и `g1`. Сводка — `g1/acceptance.json`:
4585 тестов, 65 туториалов, 151 Markdown-пример, восемь численных baseline,
минимальный venv и пять независимых provider wheels. Это предыдущий срез,
не повтор всех проверок после новых серверных изменений.

В `src` только `planner` и `app`. Публичный импорт —
`from planner import MissionPlanner`; core не импортирует app. Локальные
MSB/physics/storage/replay остаются в planner, HTTP/auth/queue — в aps_app.
Короткие MSB type IDs сохранены; миграция старого пакета работает на копии.
Прежнего Python import shim нет; старые provider wheels пересобираются.
Сценарный runtime не восстанавливать. Численные модели в продолжении G2 не менялись.

G2 начат с чистого `c5f72aed`: `g2/resume/checkout`, 937 Python-файлов и
собственный baseline из 11 проверок. В commit уже был QueueStore
SQLite/PostgreSQL с lease/fencing; эта работа не была отражена в прежней SESSION.
Карта после первого продолжения — `g2/resume/final-checkout`, 946 файлов.

## Уже работающий короткий маршрут G2

- Общая Database, служебные ревизии/ветви/ACL; канонические MissionProject
  и journals находятся в CAS. Fork ветви не читает и не копирует большие байты.
- Защищённая main, личные ветви, independent edit/run, проекция JSON pointers.
  Configure вызывает прежнюю MSB-операцию, сохраняет черновик до проверки;
  конфликт возвращает base/current и не теряет предложенный текст.
- HTTP `/api/v1`: projects, membership, branches, configure, drafts,
  страницы событий, submit/status/result. Старые endpoints закрыты для
  зарегистрированных управляемых проектов, файлов и jobs. Прежние проекты
  не переводятся в новую модель доступа молча.
- Сетевой Idempotency-Key и queue row принимаются одной транзакцией.
  JobManager получает immutable snapshot; отдельный worker сохраняет
  input revision в RunManifest. Изменение head не меняет принятый job.
- Конфигурации ветвей остаются в своих снимках. Общий output store публикует
  только результаты, не подменяя индексы входов других ветвей.
  Вложенные external/admin операции без разрешения отклоняются до dispatch.
- ACL резервируется до файлов нового проекта. Сбой создания не открывает
  его через старый API. Один lock order: project file lock, затем SQL.

Сводка первого продолжения — `g2/resume/acceptance.json`: 19 проверок
PostgreSQL, 13 из установленного wheel и 43 связанные проверки прежних
HTTP/публикаций/recovery/JobEnvelope. Wheel там относится к этому прежнему
срезу G2 и ещё не включает работу с аккаунтами ниже.

## Аккаунты и токены — текущее продолжение

Код находится в `aps_app.auth`, Alembic 0004 и общих HTTP/project adapters.
Протоколы — `build/verification/app/g2/identity`.
Сводка этого среза — `identity/acceptance.json`; последние пересобранные
wheel после документационного переноса указаны выше.

- AuthStore теперь использует общую SQLite/PostgreSQL Database. `user_id`
  неизменяемый; login отдельно. Парольные хэши Argon2id и HMAC credentials
  не попадают в MSB-проекты. Ключ закреплён за базой; несовпадение отклоняется.
  API, bootstrap CLI и миграция используют общий выбор ключа: явный аргумент,
  /run/secrets/session_key, затем system/session.key. Обнаруженное расхождение
  прежнего CLI/API исправлено и проверено на обоих backend и в wheel.
- Bootstrap и защита последнего admin сериализованы. Удаление аккаунта
  деактивирует вход и отзывает credentials, сохраняя ID/имя/авторство.
  Пароль/глобальная роль отзывают все сессии и токены.
- `aps auth-migrate`: dry-run, expected source digest, SQLite backup,
  проверка копии, атомарный импорт старых hashes/sessions/backoff/audit.
  Исходные файлы и научные снимки/конверты не переписываются. Потерянный
  local receipt восстанавливается по SQL receipt без повторного импорта.
  Общая DB factory не позволяет выбрать старую auth.sqlite или backup
  целевой базой, в том числе при создании JobManager.
- Служебные ссылки старых участников получают стабильные ID. Открытый
  режим имеет отдельный `local:open-access`. Неоднозначный старый субъект
  при совпадении с реальным логином даёт AUTH_IDENTITY_AMBIGUOUS.
- Токены ограничены одним проектом, scopes, audience и сроком. Выдача
  через browser session/CSRF; список без secret, явный отзыв. Bearer не
  допускается к legacy/admin/token management и чужим проектам.
- Права токена пересекаются с текущими правами участника. Смена membership
  отзывает старые токены этого проекта; re-add не восстанавливает их.
  Выдача сериализована с отзывом. Добавлена конкурентная проверка этой гонки.
- JobEnvelope/RunManifest получают user_id, credential_id, agent_id;
  secret отсутствует в request/manifest/journal/worker log. Это проверка
  протокола на тестовом agent_id, не живой агент и не закрытие A21.

Окончательные полученные проверки:

- `accounts-final.xml`: 17/17 SQLite, пик cgroup 199.20 MiB;
  `accounts-postgres/tests.xml`: те же 17/17 PostgreSQL, пик 274.52 MiB.
  Включены конкурентные bootstrap/last-admin/token-revoke, источники ключа,
  backup/reconciliation и запрет записи в legacy source.
- `auth-regression.xml`: 13/13 open/password HTTP и граница пакетов;
  `queue-regression.xml`: 20/20 QueueStore/JobEnvelope с отдельным worker.
- `installed-http.xml`: 6/6 маршрутов проектов/Bearer/worker из wheel,
  включая окончательный key loader; пик cgroup 282.18 MiB.
- `consumer/wheels/aps_app-0.1.0-py3-none-any.whl`: новый wheel, 191367 bytes;
  hashes — `consumer/app-wheel.json` и `package-contents.json`. Core wheel
  переиспользован из G1; численные исходники не менялись.
- `installed-runtime.log`: проверены RECORD и места импорта;
  `installed-accounts.xml`: 17/17 auth/migration из wheel без src.
  Это consumer с зависимостями `.venv` через документированный `.pth`.

Описание текущего поведения: `docs/app/deployment/AUTH.md`,
`docs/app/architecture/PROJECTS.md`. Новых scientific/GPU/target-server доказательств нет.

## Следующие обязательные части G2

1. Завершить отдельный admission/исполнение выбранной среды по manifest,
   не импортируя научные providers в API. Нужны job input staging, отдельный
   writable store, сбор/проверка outputs и публикация общим координатором.
2. Ресурсные leases, waiting-for-resource, отдельные workspace/job и launcher;
   привязка к pinned environment. Полная изоляция ещё отсутствует.
3. Редактирование разрешённых полей производной конфигурации. Сейчас configure
   требует записи целого нового объекта; частичное чтение уже проецируется.
   Run пока требует чтения всего снимка; не расширять права автоматически.
4. Межпроектный fork/доступ к CAS, миграция legacy projects/jobs, полная
   идемпотентность новых изменяющих HTTP-команд, crash/reconciliation проверки.
   Завершить серверную cookie/origin политику и границы IDE origin.
5. Rootless поставка; затем интерфейсы и остальной объём G3–G7 по CURRENT.

## Условия продолжения

Все вычисления, импорты, сборки и поиски — последовательно через local_check:
1 GiB, swap 0, 1 CPU, 128 задач, 60 s; только туториалы --tutorial до 600 s.
rg внутри cgroup вызывается абсолютным путём из VS Code extension (обычного
rg в service PATH нет). Сохранять handles и ждать их завершения.

Проверочные consumer venv переиспользуют научные зависимости из `.venv` через
записанный `.pth`, но собственные planner/app импортируют из wheel без src.
Это не чистая установка полного научного стека; минимальный core проверялся
отдельно в G1. Промежуточная версия 0.1.0 не является новым опубликованным
релизом; перед выпуском нужны однозначные версии API/app/providers.

Авторизованный целевой сервер/GPU и живой агентный маршрут ещё не проверены.
Недостающие стенды не блокируют независимую реализацию. Полную Goal не
объявлять завершённой по одному маршруту или номинальному научному результату.
