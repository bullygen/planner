# Запуск APS в Docker или Podman

Инструкция для первого запуска на Ubuntu 24.04 LTS (x86-64). Понадобятся
`sudo`, интернет, доступ на чтение к репозиторию `bullygen/planner` и каталог
`Files` из комплекта научных данных SOAP. На этой рабочей машине он лежит в
`build/aps/projects/model-inputs/models/soap/Files` текущего checkout. В чистый
Git-клон эти 11 файлов не входят. [Состав комплекта и SHA-256](../../../external/dependency_manifests/soap-assets.lock.json)

Все команды вводите **на хосте в одном терминале Bash**. Выберите один блок
подготовки движка, затем выполните «Установку» и «Запуск». В контейнере
`aps` будут работать веб-сервер с Workbench, worker и trainer. Установка включает
GDS, SOAP, ARIADNA и Decision Transformer с PyTorch для CPU. Порт 8080 и
имена `aps`, `aps-install`, `aps-data` должны быть свободны. Интерфейс без пароля будет доступен
только с этой машины. Отдельная IDE code-server входит в [поставку с изолированными рабочими местами](README.md#изолированные-профили-local-и-server).

## Docker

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

## Установка

При первом входе GitHub предложит авторизоваться через браузер. На запрос
`Каталог Files` укажите полный путь на хосте. Том `aps-install` сохраняет
исходники и установленные пакеты, том `aps-data` — проекты, научные данные и результаты.

```bash
(
  set -euo pipefail
  sudo apt-get install -y ca-certificates curl git gh python3
  gh auth status --hostname github.com >/dev/null 2>&1 ||
    gh auth login --hostname github.com --git-protocol https --web
  read -er -p 'Каталог Files: ' soap_files
  test -r "$soap_files/de440.bsp" || { echo "Не найден $soap_files/de440.bsp" >&2; exit 1; }

  stage=$(mktemp -d)
  trap 'rm -rf -- "$stage"' EXIT
  gh repo clone bullygen/planner "$stage/planner" -- --depth 1
  ephemeris=linux_p1550p2650.440t
  curl -fL --retry 3 -o "$stage/$ephemeris" \
    "https://ssd.jpl.nasa.gov/ftp/eph/planets/Linux/de440t/$ephemeris"
  test "$(stat -c %s "$stage/$ephemeris")" -eq 112720608

  image=docker.io/library/ubuntu:24.04
  ctr pull "$image"
  ctr volume create aps-install
  ctr volume create aps-data
  ctr run -d --name aps -w /opt/aps -p 127.0.0.1:8080:8080 \
    -v aps-install:/opt/aps -v aps-data:/opt/aps/build/aps "$image" sleep infinity
  tar -C "$stage/planner" -cf - . | ctr exec -i aps tar --no-same-owner -xf - -C /opt/aps
  models=/opt/aps/build/aps/projects/model-inputs/models
  ctr exec aps mkdir -p "$models/soap/Files" "$models/ariadna"
  ctr cp "$soap_files/." "aps:$models/soap/Files/"
  ctr cp "$stage/$ephemeris" "aps:$models/ariadna/$ephemeris"

  ctr exec aps bash deploy/container-install.sh --with-science
)
```

## Запуск

Выполните после успешной установки. Для повторного запуска после остановки
контейнера в новом терминале сначала введите строку `ctr() { ...; }` из раздела
своего движка.

```bash
ctr start aps &&
  ctr exec -d aps bash deploy/container-start.sh --public-host 127.0.0.1 &&
  curl -fsS --retry 30 --retry-all-errors --retry-delay 2 http://127.0.0.1:8080/health
```

Когда `/health` вернёт `service=mission-planner` и `status=ok`, откройте
**http://127.0.0.1:8080/workbench/**.

## Обновление после исправления

### Локальный Docker — две команды

После первого запуска оставьте контейнер `aps` и его тома на машине. Когда
исправление закоммичено в ветку `main`, выполните обе команды из рабочей копии
APS **на хосте**.

```bash
git push origin main &&
bash deploy/docker-update.sh
```

Первая команда публикует коммит на GitHub. Вторая получает опубликованную
`main` с учётными данными хоста, останавливает APS, обновляет тот же контейнер
в системном Docker и собирает приложение с научными пакетами. Проекты и БД
остаются в томе `aps-data`. После запуска трёх ролей и проверки `/health`
в терминале появятся полный SHA и адрес Workbench. Откройте страницу заново.

### Продакшен через PPWMS

Один раз откройте **Настройки** существующего эксперимента с репозиторием
`git@github.com:bullygen/planner.git` и веткой `main`. В поле **Команды внутри
repository** добавьте `--update` сразу после имени скрипта. В начале команды
получится `bash deploy/container-start.sh --update`; сохраните прежние аргументы
публичного адреса и порта, пути `APS_CONTAINER_STATE`, `APS_DATA_ROOT` и настройку
**Отдельная сессия tmux**.

После каждого `git push origin main` дождитесь завершения активных расчётов и
нажмите **Стоп** → **Клонировать / git pull** → **Старт**. Git-кнопка получает
новый коммит с ключом эксперимента. При старте APS сравнивает его с ревизией
активной установки и собирает изменившуюся версию. Повторный старт той же
ревизии сразу поднимает службу.

В **Последнем логе запуска** сверьте строку «Запуск ревизии APS» с SHA коммита
на GitHub. После строки «Планировщик запущен в контейнере» откройте Workbench
по прежнему адресу. Проекты, контейнер и настроенный проброс порта сохраняются.
