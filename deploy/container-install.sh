#!/usr/bin/env bash
# Все системные и Python зависимости устанавливаются внутри текущего контейнера.
set -euo pipefail
APS_REPOSITORY=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
if [[ ${1:-} == --help ]]; then
    echo 'bash deploy/container-install.sh [--without-soap | --finalize-soap]'
    echo 'Настройки: APS_DATA_ROOT, APS_CONTAINER_STATE, APS_BUILD_JOBS (по умолчанию 2).'
    echo 'Files можно скопировать после установки; --finalize-soap проверяет и активирует готовый SOAP.'
    exit 0
fi
if (( $# > 1 )) || [[ $# == 1 && $1 != --without-soap && $1 != --finalize-soap ]]; then
    echo 'Поддерживаются --without-soap и --finalize-soap; параметры путей/сборки задаются через ENV.' >&2
    exit 2
fi
if [[ ! -e /.dockerenv && ! -e /run/.containerenv && -z ${container:-} ]]; then
    echo 'Запустите скрипт внутри контейнера Ubuntu/Debian, не на серверном host.' >&2
    exit 2
fi
if (( EUID != 0 )); then
    echo 'Установку нужно выполнить от root внутри контейнера; host root не нужен.' >&2
    exit 2
fi
source /etc/os-release
if [[ ${ID:-} != ubuntu && ${ID:-} != debian ]]; then
    echo 'Этот установщик поддерживает контейнеры Ubuntu и Debian.' >&2
    exit 2
fi
export APS_CONTAINER_STATE=${APS_CONTAINER_STATE:-"$APS_REPOSITORY/build/container"}
if [[ -z "${APS_DATA_ROOT:-}" ]]; then
    APS_DATA_ROOT="$APS_REPOSITORY/build/aps"
    if [[ ! -e "$APS_DATA_ROOT" && -d "$APS_REPOSITORY/data/projects" ]]; then
        APS_DATA_ROOT="$APS_REPOSITORY/data"
    fi
fi
export APS_DATA_ROOT
export APS_BUILD_JOBS=${APS_BUILD_JOBS:-2}
if [[ ! $APS_BUILD_JOBS =~ ^[1-9][0-9]*$ ]]; then
    echo 'APS_BUILD_JOBS должен быть положительным целым числом.' >&2
    exit 2
fi
mkdir -p -- "$APS_CONTAINER_STATE"
# Ubuntu/Debian поставляют flock в util-linux. Блокировка общая со start.
exec 9>"$APS_CONTAINER_STATE/service.lock"
flock -n 9 || { echo 'Планировщик или другая установка уже работают; сначала остановите их.' >&2; exit 2; }
if [[ ${1:-} == --finalize-soap ]]; then
    APS_INSTALLED_PYTHON="$APS_CONTAINER_STATE/active/venv/bin/python"
    if [[ ! -x $APS_INSTALLED_PYTHON ]]; then
        echo 'Сначала выполните bash deploy/container-install.sh.' >&2
        exit 2
    fi
    exec "$APS_INSTALLED_PYTHON" -I "$APS_REPOSITORY/deploy/container_install.py" --finalize-soap
fi
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends python3 python3-venv build-essential \
    git openssh-client pkg-config libjsoncpp-dev ca-certificates fonts-dejavu-core
python3 -m venv "$APS_CONTAINER_STATE/bootstrap"
"$APS_CONTAINER_STATE/bootstrap/bin/python" -m pip install \
    -r "$APS_REPOSITORY/external/dependency_manifests/container-bootstrap.lock"
exec "$APS_CONTAINER_STATE/bootstrap/bin/python" "$APS_REPOSITORY/deploy/container_install.py" "$@"
