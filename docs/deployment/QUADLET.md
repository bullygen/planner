# Сервер: Git по SSH → контейнерная сборка → запуск одной командой

RAM каждой роли ограничена `MemoryMax`; swap для сервисов запрещён,
`OOMPolicy=kill` завершает группу при нехватке памяти. Администратор согласует
суммарные лимиты web/worker/trainer с RAM сервера. Подробности и предварительная
оценка плотных научных матриц: [MEMORY_USAGE.md](MEMORY_USAGE.md).

На host устанавливаются rootless Podman, systemd user и Python 3. Остальные
зависимости, включая Git client, компилятор, GDS, SOAP и Python packages,
устанавливаются и собираются внутри контейнеров. Launcher не монтирует Podman
socket в контейнер. Он управляет контейнерами через host CLI.

```text
python3 deploy.py up --config server.json
  → fetcher: git clone / git pull --ff-only через временный SSH secret
  → builder: external/dependency_manifests/sources.lock.json, wheels, установленный пакет и тесты
  → builder без сети: native SOAP + certificates в постоянном /data
  → runtime: aps-web + aps-worker + aps-trainer через rootless Quadlet
```

Код команд: [deploy.py](../../deploy/deploy.py),
[пример конфигурации](../../deploy/server.example.json),
[Containerfile](../../Containerfile). Пример настроен на
`git@github.com:bullygen/planner.git`, ветка `main`; для собственного fork
измените `repository_url`. Пути, адрес сервера, TLS и бюджеты заполните для
своей установки.

## 1. Host

Поддерживаемый целевой профиль — Linux x86-64, cgroups v2, Podman 5.x с Quadlet,
systemd user. Для Debian 13:

```bash
sudo apt-get update
sudo apt-get install -y podman uidmap slirp4netns fuse-overlayfs python3 openssh-client
podman --version
podman info --format '{{.Host.Security.Rootless}} {{.Host.CgroupsVersion}}'
```

Для Fedora:

```bash
sudo dnf install -y podman python3 openssh-clients
```

Если дистрибутив поставляет более старый Podman, сначала установите поддерживаемую
версию по [официальной инструкции](https://podman.io/docs/installation).
Сервис запускается от отдельного непривилегированного пользователя, например
`planner`. Один раз разрешите его user services после выхода из SSH:

```bash
sudo loginctl enable-linger planner
```

Дальнейшие команды выполняются из SSH-сессии пользователя `planner`, без sudo.
Наличие linger проверяется `loginctl show-user planner -p Linger`.
Не устанавливайте GDS, SOAP, NumPy, PyTorch или CMake в системный Python host.

## 2. SSH deploy key и доверие к Git host

Создайте отдельный ключ, предоставьте его публичной части **read-only** доступ
к репозиторию в настройках Git hosting:

```bash
mkdir -p ~/.ssh
chmod 700 ~/.ssh
ssh-keygen -t ed25519 -f ~/.ssh/aps_deploy -N '' -C aps-server-readonly
chmod 600 ~/.ssh/aps_deploy
```

Добавьте проверенный host key Git hosting в `~/.ssh/known_hosts`. Fingerprint
сравните с опубликованным самим hosting значением. Launcher использует
`StrictHostKeyChecking=yes`, `IdentitiesOnly=yes`, `BatchMode=yes`; автоматического
принятия неизвестного server key нет. `ssh-keyscan` сам по себе не подтверждает
подлинность полученного ключа.

Перенесите на сервер только launcher и заполненный JSON, например через `scp`:

```bash
scp deploy/deploy.py deploy/server.example.json planner@SERVER:~/
```

Назовите заполненный файл `server.json`. Private key и known_hosts передаются
fetcher-контейнеру через временные Podman secrets, затем secrets удаляются.
Ключ не копируется в build context и недоступен web/worker/trainer.

## 3. Конфигурация сервера

Основные поля `server.json`:

| Поле | Содержание |
|---|---|
| `repository_url`, `branch` | SSH URL и ветка; обновление только fast-forward |
| `deploy_key`, `known_hosts` | Абсолютные host paths к отдельному ключу и проверенным host keys |
| `install_root` | Постоянный каталог установки: `source/`, `setup/`, `data/`, receipts |
| `bind_address`, `port` | Адрес host, на котором опубликован веб-сервис |
| `allowed_hosts` | Имена/IP, с которыми браузер обращается к серверу; это проверка HTTP Host, не IP allowlist клиентов |
| `tls_certificate`, `tls_key` | Сертификат и ключ HTTPS, доступные пользователю сервиса |
| `allow_insecure_lan` | По умолчанию false; true явно разрешает HTTP в доверенной локальной сети |
| `bootstrap_password_file` | Файл первоначального пароля admin, не менее 12 символов |
| `worker_cpus`, `worker_memory` | CPU и RAM вычислительного процесса |
| `trainer_cpus`, `trainer_memory` | CPU и RAM процесса очереди обучения |
| `web_cpus`, `web_memory` | CPU/RAM web; по умолчанию 2 / 2G |
| `build_cpus`, `build_memory`, `build_jobs` | CPU/RAM fetch, сборки и подготовительных проверок; по умолчанию 2 / 4G / 2 compiler jobs |
| `job_limits` | Первоначальные бюджеты заданий до настройки через GUI; включая `cpu_count` |
| `soap` | true для сборки native КА; false для установки только антенного workflow |

Конфигурация — JSON object с перечисленными полями. Неизвестное имя поля,
строка вместо числа/флага или неполная пара TLS — ошибка до выполнения команд.
Например, нужны `"soap": false` и `"port": 8000`, а не `"false"` и `"8000"`.
`allowed_hosts` задаётся непустым списком конкретных ASCII имён или IP **без
порта, URL и wildcard**. Регистр имён и полная/сокращённая запись IPv6
нормализуются; для международного имени используйте ASCII Punycode.

`bind_address` — IPv4 или IPv6 адрес без порта и zone ID; имя сетевого
интерфейса или DNS здесь не используется. Например, `"bind_address": "::1"`
даёт `PublishPort=[::1]:8000:8000`; для IPv6 loopback укажите
`"allowed_hosts": ["[::1]"]`. Публикация адреса соответствует
[формату Podman](https://docs.podman.io/en/stable/markdown/podman-run.1.html#publish-p-hostip-hostport-containerport-protocol).
HTTP проверяет имя/IP в `Host`, сохраняя исходный заголовок для проверки Origin.
Неверный, повторный или отсутствующий Host возвращает `HOST_FORBIDDEN` (400);
неверный Origin изменяющего запроса — `ORIGIN_FORBIDDEN` (403).
Разделение IPv6 и порта учитывает формат
[HTTP Host](https://www.rfc-editor.org/rfc/rfc9110.html#section-7.2).

SSH repository URL допускает формы `git@host:group/repo.git` и
`ssh://git@host:2222/group/repo.git`, включая IPv6 host в скобках; пароль
в URL не допускается. Формы сверены с [Git URLs](https://git-scm.com/docs/git-clone#_git_urls).
Профиль использует ASCII имена веток из букв, цифр, `_`, `-`, `.`, `/`;
пустые компоненты, `.lock`, начальная точка компонента и другие запрещённые
сочетания проверяются по [правилам Git](https://git-scm.com/docs/git-check-ref-format).
Пути могут содержать пробелы; управляющие символы, `\\`, `"`, `%`, `:`, `,`
не допускаются из-за формата Quadlet/volume. Относительный путь вычисляется
от текущего каталога launcher; в серверном профиле предпочтительны абсолютные пути.

До `fetch/build` команда `up` проверяет существование и читаемость deploy key,
known_hosts, настроенной пары TLS и первоначального password file. После
создания `data/system/auth.sqlite` старый password file для обновления не нужен.
Проверка читаемости не удостоверяет SSH host key или цепочку сертификата.
Содержимое секретов не выводится. Предпросмотр без Podman и без наличия ключей:

```bash
python3 ~/deploy.py render --config ~/server.json
```

После установки откройте **«Ресурсы»**. Admin может менять бюджеты новых
заданий без перезапуска; planner выбирает значения в пределах политики.
Постоянная политика: `/data/system/resource-policy.json`. GUI показывает
пределы worker/trainer из deployment metadata, даже когда web имеет меньшую RAM.
Чтобы увеличить потолок службы, измените конфигурацию выше и обновите сервис.
Бюджет задания не является резервированием RAM; подробности контроля RSS и
affinity — в [COMPUTE_BUDGETS.md](COMPUTE_BUDGETS.md).

Для памяти используются целые `M`/`G` (двоичные единицы), для CPU/jobs —
положительные целые. Число compiler jobs не превышает build CPU. Стадии образа
собираются последовательно (`--jobs=1`), CMake/Make получают `build_jobs`.
Каждая команда fetch/build/bootstrap/check/rollback получает RAM/CPU лимиты,
`--memory-swap` равен `--memory` (swap 0). Это требует rootless cgroup v2;
при невозможности установить ограничения команда завершается ошибкой.
Параметры сверены с [Podman build](https://docs.podman.io/en/stable/markdown/podman-build.1.html);
равные RAM и RAM+swap покрыты [upstream тестом Podman](https://github.com/containers/podman/blob/main/test/e2e/run_memory_test.go).
Эти настройки не ограничивают сам host-процесс Podman, загрузку слоёв и page
cache вне build-контейнера; оставляйте запас памяти ОС и работающим службам.

`bind_address=127.0.0.1` доступен локально и через SSH tunnel. Для LAN задайте
реальный адрес сервера или `0.0.0.0`, добавьте имя/IP в `allowed_hosts` и настройте
firewall отдельно. Launcher не меняет firewall/router и не включает UPnP.
Прямая выдача HTTPS реализована Uvicorn. Сертификат должен соответствовать имени,
по которому открывается браузер. Его обновление выполняет администрация сервера;
после замены перезапустите `aps-web.service`.

Первый пароль создайте без его появления в командной строке:

```bash
mkdir -p ~/.config/aps
chmod 700 ~/.config/aps
read -rsp 'Первоначальный пароль admin: ' APS_INITIAL_PASSWORD
printf '%s' "$APS_INITIAL_PASSWORD" > ~/.config/aps/admin-password
unset APS_INITIAL_PASSWORD
chmod 600 ~/.config/aps/admin-password
```

Первичная учётная запись создаётся отдельной bootstrap-командой. Повторный
`up` существующий пароль не меняет. После первого входа смените его в справочном
окне UI; последующих пользователей добавляет admin на вкладке администрирования.

## 4. Научные inputs SOAP

Git/PyPI зависимости загружаются автоматически по lock-файлам. Статические
SOFA/CSPICE библиотеки и headers установщик копирует из закреплённого checkout
SOAP в runtime `libs/`; вручную переносить их не нужно. Для этого Quadlet
профиля перед первой установкой с `soap=true` перенесите научные входы `Files` в:

```text
<install_root>/data/system/simulators/soap/Files/
```

Источник текущего комплекта в рабочем checkout:
`data/system/simulators/soap/Files/`. Состав и hashes описаны в
[DEPENDENCIES.md](DEPENDENCIES.md) и `external/dependency_manifests/soap-assets.lock.json`.
Native binary host переносить не нужно: он пересобирается под ABI контейнера.
Отсутствующая/изменённая библиотека или отсутствующий/пустой обязательный
вход останавливает проверку с точным списком файлов. Содержимое научных
`Files/` может отличаться от исторического комплекта; оно проверяется SOAP,
а фактические хеши записываются в паспорт сертификации.
Для установки в существующем контейнере **до загрузки Files** используйте
двухэтапный shell-порядок из [SERVER.md](SERVER.md).

## 5. Установка и обновление — одна команда

```bash
python3 ~/deploy.py up --config ~/server.json
```

При первом запуске выполняется clone. При следующих — `git pull --ff-only`.
Локальные изменения checkout, несовпадающий origin или другая ветка останавливают
обновление. Launcher не выполняет reset/clean и не удаляет пользовательские данные.

После получения source builder сам клонирует внешние GDS/SOAP/SRP/HighFive на
commits из `external/dependency_manifests/sources.lock.json`, собирает wheels и устанавливает Python lock.
C++ `resource_core` входит в wheel приложения. Перед активацией выполняются
pytest в builder, отдельная проверка установленного runtime и native SOAP
certificates. Pytest использует исходники из build context и сам по себе
не подтверждает содержимое wheel. Runtime запускается по точному image ID;
`deployment.json` сохраняет Git commit, image IDs, hash source lock и результат
`runtime_check`.

Та же revision передаётся в builder как `APS_BUILD_GIT_COMMIT` и входит в
`data/build-source.json` установленного пакета. Проверка runtime получает
`--expected-revision` и отклоняет другой commit до остановки действующих
служб. Паспорт сохраняется в `software_manifest.application_source`, включая
контракты обученных моделей. Подробности статусов `checkout`, `build_argument`,
`source_archive`, `unversioned` — в [описании происхождения](../development/PROVENANCE.md).

[Проверка runtime](../../scripts/check_runtime.py) запускается через `python -I`
в конечном образе, без checkout в путях импорта. Она сверяет файлы APS/GDS
с RECORD установленных wheels, импортирует native расширения, проверяет
версию GDS по source lock, регистрацию сценариев и выдачу файлов UI через HTTP.
Вход, каталог MSB и автономные инструкции проверяются на временном пустом
хранилище; научные задания не создаются. Контейнер работает без сети, с
read-only root и отдельным `/tmp`; ключи и постоянный `/data` не монтируются.
Используются настраиваемые `build_memory`/`build_cpus`. Отказ этой проверки
останавливает обновление **до остановки действующих служб**.

Для проверки уже установленного wheel в отдельном окружении:

```bash
python -I scripts/check_runtime.py
```

Для проверки также собранной автономной документации добавьте
`--docs-root /путь/к/build/api`. Эта команда проверяет поставку и HTTP внутри
процесса; сетевой доступ к серверу, TLS и восстановление после reboot
проверяются отдельно. Editable install намеренно отвергается.

Образы строятся до остановки действующего сервиса. Затем три собственных сервиса
останавливаются; launcher подтверждает состояние каждой роли перед изменением
общих файлов. SOAP пересобирается и активируется, устанавливаются Quadlet units.
Units находятся в `$XDG_CONFIG_HOME/containers/systemd` либо
`~/.config/containers/systemd`; снимок перед активацией сохраняет также внесённые
администратором изменения этих трёх файлов. Другие службы не затрагиваются.
Поиск файлов и применение `[Install]` при `daemon-reload` соответствуют
[Quadlet](https://docs.podman.io/en/stable/markdown/podman-systemd.unit.5.html).

При ошибке инициализации, установки units, запуска, health или записи receipt:

1. Launcher останавливает все три роли, включая частично запущенные новые.
2. Если прежняя native установка была заменена, возвращает её и сверяет
   `active` в `status.json` с состоянием до обновления.
3. Восстанавливает снимок Quadlet-файлов и выполняет `daemon-reload`.
4. При наличии предыдущего deployment запускает прежние службы и проверяет
   `/health`. Host и режим HTTPS этой пробы берутся из фактически работающего
   контейнера, поэтому изменение `server.json` не мешает проверке старой версии.

Остановка должна предшествовать возврату общих native файлов. Сам `start`
не является перезапуском; семантика остановки и повторного запуска описана в
[systemctl](https://github.com/systemd/systemd/blob/main/man/systemctl.xml).
При сбое первой установки новые Quadlet-файлы удаляются, службы остаются
остановленными. SQLite, проекты, пароль admin и подготовленные native assets
сохраняются в `data/`; после исправления причины повторите `up`.

Новый `deployment.json` записывается только после успешной health-проверки;
команда с неудачной активацией возвращает ошибку, даже если откат удался.
Если не удался и откат, launcher сообщает обе ошибки и повторно пытается
остановить роли. В таком состоянии receipt описывает последнюю успешную
установку, а не гарантированное текущее состояние. Проверьте журнал, unit-файлы
и `data/system/simulators/soap/status.json` перед `start` или перезагрузкой
сервера; автоматическое восстановление при недоступном systemd или ошибке
записи не гарантируется.

Рабочие задания получают возможность паузы; незавершённый процесс после сбоя
отображается как PAUSED и требует осознанного продолжения.

После успешного запуска:

```bash
python3 ~/deploy.py status --config ~/server.json
journalctl --user -u aps-web -u aps-worker -u aps-trainer -n 100
```

`start` и `stop` управляют уже установленной версией без Git и сборки:

```bash
python3 ~/deploy.py stop --config ~/server.json
python3 ~/deploy.py start --config ~/server.json
```

Рабочие worker/trainer имеют `Network=none`. Web читает локальное хранилище;
startup не делает Git/PyPI-запросов. Пользовательский пароль сервера хранится
Argon2id hash; sessions и audit находятся в `data/system/`, вне project bundle.

## 6. Проверка настоящего сервера

Launcher проверяет `/health` и идентичность сервиса внутри контейнера. Это не
заменяет внешнюю проверку TLS, доступа через сеть и сохранности после reboot:

1. Откройте HTTPS URL с другого компьютера, войдите, создайте учебный проект.
2. Запустите полный антенный расчёт, откройте расписание, график и RunManifest.
3. Выйдите из SSH; проверьте, что UI и workers продолжают работать.
4. Перезагрузите сервер; проверьте три user services, сохранённый проект и очередь.
5. Выполните обновление через `up`, сверив `deployment.json` с ожидаемым commit.
6. Экспортируйте проект, импортируйте под новым именем и проверьте hashes/replay.

На текущем рабочем host Podman отсутствует. Containerfile/launcher проходят
проверку кода, формирования команд и отката на модели состояний служб:
проверены отказы инициализации/запуска/health/записи, первая установка,
сохранность пользовательских файлов и ошибки самого отката. Native SOAP в
этих тестах не запускается. Полная серверная приёмка с rootless
Podman, SELinux, TLS, logout/reboot здесь **не выполнена**. Не путайте локальные
Python/native/browser проверки с этим списком.

Параметры Quadlet сверены с
[официальной документацией Podman](https://docs.podman.io/en/stable/markdown/podman-systemd.unit.5.html).
Базовый Python image закреплён digest в `deploy/images.lock.json` и проверен
через Docker Registry. Версии apt packages фиксируются в build receipt установленного
образа; пересборка через другой apt snapshot может дать другой image ID.
