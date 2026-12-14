# Запуск APS в Docker или Podman

Для первого запуска на Ubuntu 24.04 LTS (x86-64) подготовьте `sudo`, доступ к интернету и ключ чтения `bullygen/planner`. Добавьте каталог научных данных SOAP `Files`. На этой машине он находится в `build/aps/projects/model-inputs/models/soap/Files`. Все 11 файлов поставляются отдельно от Git. [Состав комплекта и SHA-256](../../../external/dependency_manifests/soap-assets.lock.json)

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

На запрос `Каталог Files` укажите полный путь на хосте. Контейнер получит
ветку `main` по SSH и выполнит установщик из своего checkout.

```bash
(
  set -euo pipefail
  ctr exec -w /opt/aps aps git pull --ff-only origin main
  sudo apt-get install -y ca-certificates curl
  read -er -p 'Каталог Files: ' soap_files
  test -r "$soap_files/de440.bsp" || { echo "Не найден $soap_files/de440.bsp" >&2; exit 1; }

  stage=$(mktemp -d)
  trap 'rm -rf -- "$stage"' EXIT
  ephemeris=linux_p1550p2650.440t
  curl -fL --retry 3 -o "$stage/$ephemeris" \
    "https://ssd.jpl.nasa.gov/ftp/eph/planets/Linux/de440t/$ephemeris"
  test "$(stat -c %s "$stage/$ephemeris")" -eq 112720608
  models=/opt/aps/build/aps/projects/model-inputs/models
  ctr exec aps mkdir -p "$models/soap/Files" "$models/ariadna"
  ctr cp "$soap_files/." "aps:$models/soap/Files/"
  ctr cp "$stage/$ephemeris" "aps:$models/ariadna/$ephemeris"
  ctr exec -w /opt/aps aps bash deploy/container-install.sh --with-science
)
```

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

Для многопользовательской установки на сервере PPWMS подготовьте отдельные origin редакторов, wildcard DNS и TLS. Серверный исполнитель использует rootless Podman, ограничения ресурсов и настройки UID/SELinux своего профиля. [Серверная установка и изоляция](README.md#изолированные-профили-local-и-server), [Настройка исполнителя](LAUNCHER.md)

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

Один раз откройте **Настройки** существующего эксперимента с репозиторием
`git@github.com:bullygen/planner.git` и веткой `main`. В поле **Команды внутри
repository** добавьте `--update` сразу после имени скрипта. В начале команды
получится `bash deploy/container-start.sh --update`; сохраните прежние аргументы
публичного адреса и порта, пути `APS_CONTAINER_STATE`, `APS_DATA_ROOT` и настройку
**Отдельная сессия tmux**.

После каждого `git push origin main` дождитесь завершения активных расчётов и
нажмите **Стоп**, затем **Клонировать / git pull** и **Старт**. Git-кнопка получает
новый коммит с ключом эксперимента. При старте APS сравнивает его с ревизией
активной установки и собирает изменившуюся версию. Повторный старт той же
ревизии сразу поднимает службу.

В **Последнем логе запуска** сверьте строку «Запуск ревизии APS» с SHA коммита
на GitHub. После строки «Планировщик запущен в контейнере» откройте Workbench
по прежнему адресу. Проекты, контейнер и настроенный проброс порта сохраняются.
