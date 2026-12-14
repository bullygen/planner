# Запуск APS в Docker или Podman

Для первого запуска на Ubuntu 24.04 LTS (x86-64) подготовьте `sudo`, доступ к интернету и ключ чтения `bullygen/planner`.

Выполняйте команды на хосте в одном терминале Bash. Выберите один блок подготовки движка. Затем выполните команды по порядку. Освободите порт 8080 и имена `aps`, `aps-install`, `aps-data`, `aps-ssh`. Контейнер `aps` содержит Workbench, worker, trainer, GDS, SOAP, ARIADNA и Decision Transformer с PyTorch для CPU. Страница входа доступна с этой машины. В локальном Docker личные редакторы code-server запускает служба хоста.

## Docker

Команды ниже создают `aps` в **системном Docker Engine** (контекст `default`).
Docker Desktop на Linux показывает контейнеры собственного движка
(`desktop-linux`). Поэтому в его окне этот `aps` не появится. Посмотреть
состояние установленного контейнера из любого терминала можно командой
`sudo docker --context default ps -a --filter name=aps`. [Как Docker Desktop работает на Linux](https://docs.docker.com/desktop/setup/install/linux/)

```bash
sudo apt-get update
command -v docker >/dev/null || sudo apt-get install -y docker.io
sudo systemctl start docker
ctr() { sudo docker --context default "$@"; }
```

## Podman

```bash
sudo apt-get update
sudo apt-get install -y podman uidmap slirp4netns fuse-overlayfs
ctr() { podman "$@"; }
```

## Создание контейнера

Том `aps-install` сохраняет checkout и установленное ПО, `aps-data` — проекты и БД,
`aps-ssh` — ключ контейнера и список известных SSH-серверов.

```bash
image=docker.io/library/ubuntu:24.04
ctr pull "$image" &&
  ctr run -d --name aps -w /opt/aps -p 127.0.0.1:8080:8080 \
    -v aps-install:/opt/aps -v aps-data:/opt/aps/build/aps -v aps-ssh:/root/.ssh \
    "$image" sleep infinity
```

## SSH-доступ контейнера к GitHub

Следующий блок создаёт ключ внутри `aps` и выводит его публичную часть.
Git использует этот ключ для операций с `origin` в `/opt/aps`.

```bash
ctr exec -i -w /opt/aps aps bash -se <<'SSH'
apt-get update
apt-get install -y --no-install-recommends git openssh-client ca-certificates
install -d -m 700 /root/.ssh
key=/root/.ssh/aps_github_ed25519
test -f "$key" || ssh-keygen -q -t ed25519 -N '' -C aps -f "$key"
test -d .git || git init -b main .
git config remote.origin.url git@github.com:bullygen/planner.git
git config remote.origin.fetch '+refs/heads/main:refs/remotes/origin/main'
git config core.sshCommand "ssh -i $key -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=/root/.ssh/known_hosts"
cat "$key.pub"
SSH
```

Скопируйте строку `ssh-ed25519 …` в **Settings**, затем **Deploy keys** и **Add deploy key**
репозитория `bullygen/planner`. Оставьте **Allow write access** выключенным.
[Ключи развёртывания GitHub](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/managing-deploy-keys#deploy-keys)

## Установка

Получите ветку `main` и установите APS внутри контейнера.

```bash
ctr exec -w /opt/aps aps git pull --ff-only origin main &&
  ctr exec -w /opt/aps aps bash deploy/container-install.sh
```

Команда без параметров и команда с `--with-science` устанавливают ARIADNA и Decision Transformer, собирают и проверяют SOAP. Установщик берёт четыре таблицы из закреплённой версии исходников SOAP. При первой установке дополнительно загружает около 305 МБ данных.

- [DE440t для ARIADNA](https://ssd.jpl.nasa.gov/ftp/eph/planets/Linux/de440t/) хранится в `projects/model-inputs/models/ariadna/linux_p1550p2650.440t`.
- [Ядро de440.bsp для SOAP](https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/) и [модель EGM2008 ICGEM](https://icgem.gfz.de/tom_longtime) хранятся в `projects/model-inputs/models/soap/Files`. Для `EGM2008.dat` используются коэффициенты степеней от 2 до 2190.

Пути указаны относительно `APS_DATA_ROOT`. При обновлении установщик использует прежний каталог данных. Для новой установки по умолчанию это `build/aps`. Установщик проверяет размер и SHA-256 по эталону сценария и [списку входов SOAP](../../../external/dependency_manifests/soap-assets.lock.json). Если серверу недоступен источник, скопируйте указанный файл из проверенной установки и повторите команду. Если файл отличается от эталона, сохраните его отдельно перед заменой. При ошибке установщик оставляет прежнюю версию активной.

Для установки без научных сценариев используйте `--without-soap`. Чтобы собрать SOAP для собственного набора входов без ARIADNA, используйте `--prepare-soap`, скопируйте каталог `Files` и выполните `bash deploy/container-install.sh --finalize-soap`.

## Настройка IDE на локальном Docker

Выполните блок **на Docker-хосте** после установки APS и при каждом обновлении редактора. Нужны пользовательская сессия systemd, Python 3, curl и доступ оператора к системному Docker Engine без `sudo`. Команды получают файлы настройки из установленного коммита контейнера. На хосте собственный Git-клон и ключ от GitHub для этого шага не требуются.

```bash
(
  set -euo pipefail
  docker --context default info >/dev/null
  stage=$(mktemp -d)
  trap 'rm -rf -- "$stage"' EXIT
  revision=$(docker --context default exec -w /opt/aps aps build/container/active/venv/bin/python -I -c \
    'import json; print(json.load(open("build/container/active/installation.json"))["source_commit"])')
  docker --context default exec -w /opt/aps aps git archive "$revision" \
    deploy/docker-ide-setup.sh deploy/docker-ide-host.py deploy/ide.Dockerfile src/app/ide_extension | tar -x -C "$stage"
  bash "$stage/deploy/docker-ide-setup.sh"
)
```

Скрипт собирает образ code-server, подключает APS к внутренней сети редакторов и включает пользовательскую службу `aps-docker-ide.service`. При старте APS прочитает конфигурацию из тома `aps-install`. Если впервые подключаете IDE к работающему APS, перезапустите APS. При повторной настройке редактора с тем же портом перезапуск APS не нужен. Открытие **IDE** в рабочей ветви запускает отдельный контейнер редактора.

## Code-server на хосте PPWMS

Для каждого пользователя и рабочей ветви APS запускает личный контейнер с терминалом при открытии **IDE**. PPWMS по-прежнему управляет экспериментом и хранит проекты. Установка ниже рассчитана на rootless Podman в Ubuntu 24.04 x86-64 с cgroup v2, netavark, aardvark-dns, пользовательским systemd и действующей [публикацией порта](README.md#публикация-порта-существующего-контейнера-ppwms). Нужны Git, Python 3.12 с venv, libjsoncpp25 и libgomp1. Используйте доверенный каталог установки APS. Из него на хост ставится программа запуска IDE.

1. Перед обновлением сохраните правки и нажмите **Остановить IDE** во всех открытых редакторах. В PPWMS нажмите **Стоп**, **Клонировать / git pull**, **Загрузить зависимости**. Оставьте контейнер PPWMS запущенным. Дождитесь сообщения об активной ревизии.
2. На хосте от имени владельца контейнера найдите его через `podman ps`. Введите имя контейнера и имя эксперимента. Команда использует стандартные пути PPWMS и порт 8080. Замените примеры имён на свои.

```bash
C=ppwms-aps
E=aps
ROOT=$(podman inspect --format '{{range .Mounts}}{{if eq .Destination "/workspace"}}{{.Source}}{{end}}{{end}}' "$C")
test -n "$ROOT" && cd "$ROOT/$E/repository" &&
  python3.12 -I deploy/ppwms-ide.py "$C" "$E" --address 193.232.4.137 --slots 3
```

3. После сообщения о готовности службы нажмите **Старт** в PPWMS. Повторите настройку на хосте при обновлении пакетов APS. При обычном перезапуске эксперимента уже созданные службы работают автоматически.
4. На рабочем компьютере откройте туннель к опубликованному порту. Замените `login` на разрешённое имя SSH. Оставьте команду работать до конца сеанса.

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8080:193.232.4.137:8080 login@193.232.4.137
```

5. Откройте [APS через туннель](http://aps.localhost:8080/workbench/) в Chromium. Войдите в свою учётную запись APS и откройте рабочую ветвь с правом редактирования. Нажмите **IDE**. Проверьте `world.py` и терминал в code-server. При прямом входе по сетевому IP личная IDE недоступна. Браузеру нужны отдельные адреса APS и каждой IDE. Все они работают через один локальный порт.

Для доступа только к APS администратор SSH может ограничить отдельную группу через `AllowTcpForwarding local`, `PermitOpen 193.232.4.137:8080`, `AllowStreamLocalForwarding no` и `MaxSessions 0` в её блоке `Match Group`. Участникам не нужны права владельца Podman. [Параметры OpenSSH](https://man.openbsd.org/sshd_config)

`--slots` ограничивает число одновременно открытых редакторов. На один редактор выделяется до 768 МиБ памяти и одного ядра. Служба завершает редактор после 30 минут простоя или 8 часов работы. Закрытие панели оставляет контейнер работающим. Для освобождения места нажмите **Остановить IDE**.

При ошибке откройте `journalctl --user -u 'aps-ide-*' -n 60` на хосте. Проверьте туннель и адрес браузера. Для отключения остановите IDE и эксперимент, отключите через `systemctl --user disable --now` службы `ИМЯ.service`, `ИМЯ-relay.service`, `ИМЯ-api.socket` и остановите `ИМЯ-api.service`. Используйте имя из сообщения установщика. В каталоге репозитория переименуйте `build/container/ide-podman/gateway.json` в `gateway.json.off` и нажмите **Старт**. Личные файлы редакторов сохраняются.

## Запуск

Дождитесь в конце установки строки **«Активная ревизия APS»** с SHA. Статус
`Up` у контейнера означает, что работает его основной процесс `sleep`.
Планировщик запускается отдельной командой. Скопируйте блок для своего движка.

**Docker**

```bash
sudo docker --context default start aps &&
  sudo docker --context default exec -it -w /opt/aps aps bash deploy/container-start.sh --public-host 127.0.0.1
```

**Podman**

```bash
podman start aps &&
  podman exec -it -w /opt/aps aps bash deploy/container-start.sh --public-host 127.0.0.1
```

Оставьте терминал открытым. Когда появится **«Планировщик запущен в контейнере»**,
откройте **http://127.0.0.1:8080/workbench/**. В локальном Docker браузер перейдёт на **http://aps.localhost:8080/workbench/**. При первом входе нажмите **Создать аккаунт**, укажите имя и пароль и нажмите **Зарегистрироваться**. При ошибке этот же терминал
покажет причину или путь к журналу роли. Чтобы проверить ответ веб-сервера,
выполните в другом терминале команду ниже.

```bash
curl --noproxy '*' -fsS http://127.0.0.1:8080/health
```

## Остановка

Чтобы остановить APS и сам контейнер из **нового терминала**, скопируйте
команды для своего движка. Первая завершит службы и дождётся освобождения
блокировки, вторая остановит контейнер. Контейнер и именованные тома останутся
на месте для следующего запуска.

**Docker**

```bash
sudo docker --context default exec -w /opt/aps aps bash deploy/container-stop.sh &&
  sudo docker --context default stop aps
```

**Podman**

```bash
podman exec -w /opt/aps aps bash deploy/container-stop.sh &&
  podman stop aps
```

В терминале, где запущен сам планировщик, `Ctrl+C` завершает службы APS.

## Обновление после исправления

### Локальный контейнер

После коммита исправления в ветке `main` выполните **первую команду в рабочей
копии разработчика, вторую — на хосте контейнера**. Вторая команда работает из
любого каталога хоста и включает контейнер `aps`, если он остановлен. Запускайте
её после успешного push. Перед обновлением сохраните файлы IDE на сервере и остановите редакторы.

**Docker**

```bash
git push origin main
sudo docker --context default start aps && sudo docker --context default exec -w /opt/aps aps bash deploy/container-update.sh
```

Если используете IDE, после обновления APS повторите [настройку IDE на хосте](#настройка-ide-на-локальном-docker) под тем же пользователем без `sudo`. Скрипт обновит образ code-server и расширение APS. Дождитесь сообщения `active` и откройте IDE.

**Podman**

```bash
git push origin main
podman start aps && podman exec -w /opt/aps aps bash deploy/container-update.sh
```

В контейнере скрипт останавливает APS, выполняет **`git pull --ff-only origin main`**
по SSH и вызывает **`bash deploy/container-start.sh --update`** из обновлённого
`/opt/aps` с адресом для локального браузера. По готовности появятся SHA и адрес
Workbench. Проекты и БД остаются в томе `aps-data`.

**Переход с прежней установки по HTTPS.** Один раз запустите существующий
контейнер командой `ctr start aps` и выполните раздел [SSH-доступ контейнера
к GitHub](#ssh-доступ-контейнера-к-github), включая регистрацию публичного
ключа. Затем выполните следующий блок. Контейнер получит код обновления по
SSH ещё до появления `deploy/container-update.sh` в старом checkout. Для
следующих коммитов используйте две обычные команды выше.

```bash
ctr exec -w /opt/aps aps bash -euo pipefail -c '
  git fetch origin main
  git show FETCH_HEAD:deploy/container_update.py |
    "${APS_CONTAINER_STATE:-/opt/aps/build/container}/active/venv/bin/python" -I - 8080
'
```

### Продакшен через PPWMS

В **Настройках** эксперимента оставьте ветку `main` репозитория
`git@github.com:bullygen/planner.git`, прежние пути данных и **Отдельную сессию tmux**.
Для установки зависимостей укажите `bash deploy/container-install.sh`, для запуска
укажите `bash deploy/container-start.sh`. Сохраните параметры публичного адреса и порта.

Дождитесь завершения расчётов. Нажмите **Стоп**, **Клонировать / git pull**,
**Загрузить зависимости**. Дождитесь сообщения «Активная ревизия APS» и нажмите
**Старт**. После сообщения «Планировщик запущен в контейнере» откройте Workbench
по прежнему адресу. Переустанавливать контейнер или создавать аккаунт заново не нужно.

Для автоматической сборки при смене ревизии добавьте `--update` сразу после имени
`container-start.sh`. В этом режиме после **Клонировать / git pull** нажмите **Старт**.
Повторный старт той же полной версии сразу запустит APS.

### Первый вход администратора

При первом старте APS создаёт администратора, если в БД ещё нет служебных ролей.
Откройте терминал контейнера PPWMS в корне репозитория. Прочитайте начальный
пароль в закрытом терминале. Не отправляйте его в журнал эксперимента.

```bash
cat "${APS_CONTAINER_STATE:-build/container}/bootstrap_admin_password"
```

Чтобы назначить начальный пароль самостоятельно, до первого старта создайте этот
файл с правами `0600` от имени пользователя запуска. Запишите в него одну строку
из 12–1024 символов. Если подключён секрет `/run/secrets/bootstrap_admin_password`,
APS читает его в первую очередь.

Войдите под именем `admin`. Если сотрудник уже работал под этим именем,
проверьте имя первого администратора в `build/container/logs/web.log`.
Откройте **Сменить пароль**. Смена пароля завершает все ваши сеансы.
Файл первого входа не меняет пароль существующей записи при следующем запуске.

Пользуйтесь HTTP только в доверенной сети. При таком подключении пароли
и данные сеанса передаются без шифрования. [Работа с учётными записями](../guide/projects.md#администрирование)
