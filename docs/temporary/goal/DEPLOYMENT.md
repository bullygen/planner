# DEPLOYMENT: поставка, очередь и изолированное исполнение APS

Статус: целевое техническое задание, не описание уже проверенной реализации.
Дата: 18 ноября 2026 года.
Связанные документы: `TZ_FULL.md`, `CONTRACTS.md`, `MIGRATION.md`, `ACCEPTANCE.md`.

Дополнение 20.11.2026: [AGENT_ACCESS](AGENT_ACCESS.md) задаёт отдельные
пользовательские агентные сессии, защищённое браузерное подключение Codex/Claude
и API Ollama в LAN. Provider endpoints/credentials настраиваются сервером;
Ollama не требует публикации APS в Интернет или прямого доступа браузера к модели.

## 1. Обязательные решения

1. Содержательный wheel импортируется как `planner`; приложение находится в `src/app` и использует этот wheel.
2. Все способы подачи вычислений используют существующие MSB-контракты, `JobEnvelope`, `RunManifest` и один жизненный цикл задания.
3. FastAPI выполняет авторизацию, валидацию, сохранение и постановку в очередь; научные операции в HTTP-процессе не исполняются.
4. Серверный профиль запускает несколько контейнеров одним rootless установщиком. Он не заменяется одним общим Python-процессом.
5. Основной образ APS поддерживает роли `api`, `coordinator`, `worker`, `trainer`, `script-runner`; IDE может иметь отдельный производный образ.
6. PostgreSQL хранит серверные метаданные; CAS хранит неизменяемые научные файлы; Git хранит код, декларации и документацию.
7. Существующие гарантии очереди и сохранения мигрируют, а не переписываются в несовместимую вторую систему.
8. Для GPU первая поставка поддерживает эксклюзивную GPU или заранее подготовленный MIG GPU instance. Дробная VRAM-квота не имитируется.

## 2. Профили установки

| Профиль | Состав | Назначение |
| --- | --- | --- |
| `library` | wheel `planner`, выбранные extras/provider wheels | Python в venv, локальные вычисления или remote SDK |
| `local` | API, coordinator, SQLite на локальном диске, CAS, запускаемые по запросу IDE/jobs | Личный компьютер; одна установка, очередь действует и здесь |
| `server` | API, coordinator, PostgreSQL, Git sync, CAS, изолированные IDE/jobs, reverse proxy | Несколько пользователей и права на проекты |

Literal all-in-one контейнер допустим только как отдельный профиль `demo-trusted`.
В нём нельзя заявлять изоляцию произвольного кода разных пользователей.
`demo-trusted` не является способом прохождения серверной приёмки.

Предлагаемые команды являются целевым интерфейсом поставки, который агент должен реализовать:

```bash
bash deploy/aps-install.sh --profile local --data-dir ./aps-data
bash deploy/aps-install.sh --profile server --data-dir ./aps-data --hostname aps.example.org
bash deploy/aps-doctor.sh --profile server
bash deploy/aps-stop.sh
```

Скрипты не вызывают `sudo`, не меняют настройки безопасности хоста и не останавливают чужие процессы.
Порт по умолчанию непривилегированный; публикация 80/443 через внешний прокси относится к подготовке хоста.
Повторный запуск установщика идемпотентен и не создаёт пустой проект поверх имеющихся данных.

## 3. Проверка подготовленности хоста

До скачивания крупных образов выполнить `aps-doctor` и сохранить машиночитаемый результат.
Проверить Linux, версию Podman, rootless-режим, user namespaces, subordinate UID/GID, cgroup v2 и делегированные CPU/memory/pids controllers.
Проверить доступность user systemd, rootless networking, места на диске и прав на каталоги/тома.
Проверить поддержку файловых блокировок и атомарного rename для локального ProjectStore/CAS.
SQLite WAL не размещать на NFS или общем сетевом filesystem.
Проверить порт, разрешённые host names, часы системы и доступ к pinned registry/репозиториям.
Для работы после logout/reboot проверить доступную политику linger; при её отсутствии предложить foreground-режим с явным статусом.
Для GPU проверить host driver, Container Toolkit/CDI, список устройств и простой запуск в целевом образе.
Отсутствующий драйвер, subordinate IDs или cgroup delegation — состояние `HOST_PREREQUISITE_MISSING`, а не команда скрытого повышения прав.
Результат doctor содержит точную проблему и необходимые действия администратора хоста; установка APS продолжается только для пригодного профиля.

## 4. Контейнерные роли и доверие

| Роль | Доступ | Чего у неё нет |
| --- | --- | --- |
| Reverse proxy | Внешний TLS, маршрутизация API/IDE | CAS и научный код |
| API | Метаданные, пользовательские операции и limited artifact service | Podman socket, исполнение произвольного кода |
| Coordinator | Очередь, leases, manifests, resource policy | Пользовательские shell-команды |
| Launcher | Ограниченные подписанные requests, rootless Podman API | Публичный HTTP endpoint и browser session |
| Job executor | Неизменяемый вход, job workspace, выделенные ресурсы | База, чужие проекты, host home, Podman socket |
| IDE workspace | Рабочая ветка конкретного пользователя/проекта, scoped APS API | Общий `/data`, административные secrets и host mounts |
| Git sync | Только разрешённый repository/branch/path и собственный credential | Пользовательские Python-сессии |

Launcher может работать отдельной доверенной службой пользователя или доверенным контейнером.
Только launcher вправе обращаться к rootless Podman socket; socket не монтируется в API, IDE и job.
На командном сервере рекомендуется выделенный заранее созданный пользователь ОС для установки APS.
API Podman предоставляет полномочия этого пользователя, поэтому launcher не принимает произвольные аргументы Podman.
Разрешённая схема launcher: зарегистрированный image digest, job ID, разрешённые volume IDs, quota profile и device ID.
Пути томов вычисляет сервер; пользователь не передаёт `/`, `$HOME`, socket или произвольный bind mount.
Вход launcher подписан/аутентифицирован, имеет срок действия и nonce; повторный start того же job не создаёт второй экземпляр.
Нельзя помещать недоверенный IDE/job в общий сетевой namespace с базой и API.
По умолчанию job имеет `network=none`; получение внешних данных выполняет отдельная разрешённая операция.
Для провайдера, которому необходима сеть, создаётся отдельный профиль с объявленными разрешениями, а не доступ ко всем внутренним портам.
Root filesystem job read-only, writable только job workspace/tmp; включены no-new-privileges, drop capabilities, предел PID и системные лимиты.

## 5. Образы и среды

Сборка многоэтапная: frontend assets и wheels создаются builder-этапами; компиляторы и Node build toolchain не попадают в обычный API runtime без необходимости.
Каждый image закреплён digest, базовый image также закреплён; создаются список пакетов, лицензий и checksum.
Научные входы, пользовательские проекты и внешние secrets не встраиваются в image.
CPU и GPU окружения имеют разные lock-файлы/образы; PyTorch/CUDA не входят в минимальный wheel.
SOAP/ARIADNA и другие внешние runtimes подключаются явно с версиями и health/probe.
Наличие общего `/health` не подтверждает научную готовность модели.
Для offline-поставки подготовить OCI archive, wheelhouse, набор разрешённых IDE extensions и локальную копию документации.
Установка offline проверяет hashes и не пытается молча обратиться к публичному CDN/Marketplace.
В runtime запрещено выполнять `pip install` глобально поверх активного окружения worker.
Новый пользовательский модуль собирается в отдельный provider wheel/environment, валидируется и получает digest.
Уже запущенное задание продолжает работу в прежнем окружении; обновление каталога не меняет его зависимости.

## 6. PostgreSQL, файлы и миграция очереди

В серверной базе хранятся accounts, membership/ACL, project/branch references, jobs, attempts, resource leases, events и sync outbox.
Большие массивы, datasets, веса и научные исходники остаются в CAS; в базе находятся ссылки с hash/size/type.
MSB BaseEntity остаётся содержательной моделью; SQL/Pydantic-структуры обслуживают транспорт и эксплуатацию.
Существующую очередь адаптировать через интерфейс storage repository, не вводя параллельные RQ/Celery-состояния.
Сохранённые `JobEnvelope`, `RunManifest`, old jobs и артефакты должны читаться после миграции.
Переход имеет dry-run, backup, versioned migration и отчёт по каждому импортированному проекту/заданию.
DB transaction не считается атомарной с файловой системой: сначала публикуются неизменяемые CAS-байты и manifest, затем подтверждается job state.
После сбоя reconciliation сверяет durable manifest и метаданные; законченный расчёт не запускается снова из-за потерянного финального UPDATE.
Экспорт/импорт использует public store contracts; прямое изменение опубликованных результатов запрещено.
Локальный SQLite-профиль использует ту же семантику repository, короткие транзакции и сериализацию конфликтующих записей.

## 7. Жизненный цикл задания

Нормативные состояния уточнить с существующей реализацией без потери прежних кодов и миграции истории.
Обязательные различимые исходы: queued, waiting-for-resource, running, pausing/paused, cancelling/cancelled, succeeded, failed, unknown-external-outcome.
Физические `FEASIBLE`, `INFEASIBLE`, `UNKNOWN`, `TIMEOUT` являются предметными результатами и не смешиваются с транспортным успехом.
Подача атомарно фиксирует user/project/branch, immutable source snapshot, входные hashes, operation contract, provider/environment digest и бюджет.
API возвращает job_id; Python и браузер получают status/events по одному протоколу.
Idempotency повторяет прежнюю заявку; отдельное явное submit создаёт отдельную заявку, как предусмотрено текущей семантикой.
При назначении coordinator выдаёт lease с монотонным fencing token и сохраняет resource reservation.
Launcher и публикация результата проверяют актуальный fencing token; старый attempt не может опубликовать новый результат.
Отсутствие heartbeat не доказывает смерть процесса: перед повтором подтвердить остановку/изоляцию старого executor.
Бюджеты, использованные simulator calls и checkpoint сохраняются при pause/resume.
Прерванная внешняя команда требует reconciliation фактического исхода; автоматический retry запрещён.
SIGSEGV/OOM/таймаут одного executor не завершает API, coordinator и другие jobs.
При остановке службы прекращается выдача новых leases, запрашивается pause/cancel и выполняется ограниченное ожидание завершения.
Принудительная остановка фиксируется в execution receipt, а не изображается успешной паузой.

## 8. Запуск Python из IDE

Текущая очередь по документации не запускает arbitrary whole-file Python; агент должен добавить зарегистрированную операцию `run_script`.
Её вход: immutable code bundle, допустимый entrypoint, environment digest, input ArtifactRef, declared outputs и budget.
Entry point адресуется внутри bundle; абсолютный host path, path traversal и symlink escape отклоняются.
Перед стартом controller размещает разрешённые code/artifact inputs в read-only input store, проверяет hashes и создаёт отдельный writable ProjectStore/run directory; post-run collector проверяет schemas/hashes и отдаёт публикацию coordinator. Job с network=none читает подготовленные локальные входы и не обращается к PostgreSQL/remote SDK.
Весь скрипт исполняется как одно bounded job в отдельном контейнере и использует локальный `planner` внутри этого контейнера.
Не выполнять научный код в API или в необособленном IDE terminal.
Кнопка APS Run создаёт snapshot и submit; редактор получает job status, logs, outputs и ссылку на manifest.
Терминал IDE предназначен для ограниченной рабочей области, проверки синтаксиса и разработки; его cgroup не даёт обходить серверные ресурсы.
`run_script` в первой версии не может ставить дочерние jobs и синхронно ждать их через ту же очередь.
При обнаружении nested enqueue-wait вернуть объяснимый отказ, чтобы единственный worker не блокировал сам себя.
Вложенные workflows потребуют отдельной будущей orchestration-семантики с parent-child budgets и отменой.
Отладка запускает отдельный ограниченный debug job; debug порт доступен только авторизованной рабочей области.
Непереносимые Python closures/живые объекты не сериализуются через pickle в серверное задание.
Для notebook взаимодействие с worker делается через submit/status/artifacts; состояние ядра не выдаётся за воспроизводимый job snapshot.

## 9. IDE workspace lifecycle

code-server запускается по запросу для пары user/project-branch, а не постоянно на каждый account.
Рабочая область получает изолированный filesystem, фиксированную среду и краткоживущий project-scoped API credential.
Прокси проверяет доступ и HTTP, и WebSocket; закрытие проекта/отзыв membership прекращает новые обращения.
IDE и пользовательские previews обслуживаются отдельно от административного origin приложения.
Мост graph↔IDE проверяет точный origin, source window, nonce, workspace и document revision и допускает только ограниченные события выбора/изменения. Разные порты одного hostname не изолируют cookies: основной сервер использует host-only __Host- cookies без Domain, IDE — другой hostname, предпочтительно отдельный site, и собственную короткую сессию. Одноразовый bootstrap не передаёт постоянный API bearer в URL. Для local/LAN документируются DNS/TLS и проверка Chromium/Firefox; при блокировке iframe cookies IDE открывается отдельной вкладкой с тем же мостом без ослабления CORS/cookie-политики.
Пакет расширений закреплён; используются разрешённые Open VSX/source-built расширения.
Microsoft Marketplace/Pylance не предполагаются доступными из-за наличия MIT у code-server.
Неактивный процесс останавливается после настраиваемого timeout; рабочие файлы и несохранённый server-side draft сохраняются.
Открытие двух вкладок одного workspace не создаёт две независимые записи файлов без контроля ревизии.
Секреты LLM-провайдера хранятся отдельной пользовательской настройкой и не попадают в Git, manifests или stdout.

## 10. CPU, RAM, GPU и диск

Quota policy различает ресурсы управляющего слоя, рабочих областей и scientific jobs.
Перед выдачей lease проверяются свободные CPU/RAM, project/user quotas, environment availability и GPU claim.
На cgroup применяются CPU, memory и pids limits; psutil остаётся наблюдением и совместимой telemetry.
Число BLAS/OMP-потоков согласуется с cpu_count, чтобы библиотечный параллелизм не обходил scheduler.
Значения RSS и cgroup memory usage записываются с именем метода; они не объявляются взаимозаменяемыми.
GPU claim содержит целое устройство или MIG GPU instance UUID/CDI ID, тип accelerator и минимальную память как admission requirement.
Scheduler выдаёт эксклюзивный lease; launcher передаёт только соответствующее CDI-устройство.
`CUDA_VISIBLE_DEVICES` не трактуется как жёсткая квота; RAM limit не трактуется как VRAM limit.
NVML-измерения записывают peak/observed VRAM, utilization и ошибки, но не заменяют аппаратную изоляцию.
Изменение MIG-конфигурации не выполняется пользовательским job; оно относится к административной подготовке хоста.
При невозможности применить обещанные hard limits server profile отказывается запускать job с точной диагностикой.
Для диска указываются поддерживаемые filesystem quotas либо честный monitored limit; monitoring не выдаётся за hard quota.
Admission учитывает свободное место CAS/workspace и резерв для служебных метаданных; disk-full не должен портить опубликованные файлы.

## 11. Учётные записи и сеть

Серверный профиль по умолчанию требует аутентификацию и TLS; существующий `AUTH_MODE=none` не переносится как default.
Первый administrator создаётся одноразовым локальным bootstrap; пароль не печатается в логах и не хранится открытым текстом.
Администратор создаёт, блокирует и удаляет accounts; удаление не уничтожает научную историю и attribution существующих результатов.
Session cookies имеют HttpOnly/Secure/SameSite; state-changing browser requests проверяют CSRF и Origin.
Trusted proxy headers принимаются только от настроенных прокси, allowed hosts задаются явно.
Python SDK получает отдельный scoped token; отзыв токена и пользователя проверяется на каждом обращении.
Права проверяются для metadata, download/upload, logs, events, IDE, Git operations и MCP, а не только для страниц меню.
Наличие artifact hash не является разрешением скачать файл.
MCP не проксирует чужие bearer tokens без проверки audience; remote и stdio paths имеют документированную авторизацию.
Действия агента сохраняют user_id и agent/session attribution; API ключ агента не даёт глобальный admin.

## 12. Git sync, backup, upgrade и rollback

Wiki-save создаёт проверенный Markdown diff, local commit и outbox item к конкретному remote head.
Successful save и successful remote sync — разные статусы; GitHub outage не маскируется успешной синхронизацией.
Branch protection соблюдается через branch/pull request; force push и молчаливое разрешение конфликта запрещены.
GitHub credential доступен только git-sync роли и ограничен требуемым repository/operation scope.
Backup включает согласованный metadata snapshot, CAS manifests/bytes, Git refs/worktrees, account data и отдельно зашифрованные secrets.
Проверка backup означает restore в пустой каталог и чтение/проверку hashes нескольких реальных проектов, а не наличие tar-файла.
Upgrade сначала проверяет новые images/wheels/migrations на копии метаданных, затем drain/stop и snapshot прежней версии.
Активный release переключается только после проверки; не изменяются зависимости работающих jobs.
Rollback возвращает image/config и совместимую схему; необратимая миграция требует restore backup, это отмечается заранее.
Старые артефакты/история не удаляются при uninstall приложения; удаление данных — отдельная явная команда.

## 13. Обязательные доказательства сдачи

- Чистые `venv` и rootless local/server установки; установка без sudo; конкретные prerequisites отражены в doctor report.
- Одновременная подача из browser и external Python SDK с общей очередью и квотами.
- Два пользователя, разные permissions, отрицательные проверки чужих artifacts/logs/events/IDE.
- OOM, segfault, lost heartbeat и crash между manifest publication и queue update без повреждения другой работы.
- CPU/RAM hard-limit probes и GPU exclusive/MIG probe на реально доступном оборудовании; отсутствие GPU обозначается как неподтверждённый gate.
- IDE cold/start/stop, восстановление файлов, работа graph/code bridge и реальный RunScript через worker.
- Logout/reboot, upgrade/rollback, offline install и backup/restore на целевой конфигурации.
- Полный журнал версий, hashes, ресурсов и экспериментальный replay через MSB на отдельном исходном проекте.
- Измерение idle overhead и throughput по `ACCEPTANCE.md`; не подменять измерения заявленными лимитами.

