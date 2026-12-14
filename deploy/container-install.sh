#!/usr/bin/env bash
# Все системные и Python зависимости устанавливаются внутри текущего контейнера.
set -euo pipefail
APS_REPOSITORY=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
if [[ ${1:-} == --help ]]; then
    echo 'bash deploy/container-install.sh [--without-soap | --prepare-soap | --finalize-soap | --with-science]'
    echo 'Настройки: APS_DATA_ROOT, APS_CONTAINER_STATE, APS_BUILD_JOBS (по умолчанию 2).'
    echo 'По умолчанию и с --with-science устанавливает ARIADNA и Decision Transformer, загружает входы и проверяет SOAP.'
    echo 'Для базовой установки без ARIADNA выберите --without-soap или --prepare-soap.'
    echo 'После --prepare-soap скопируйте Files и выполните --finalize-soap для активации SOAP.'
    exit 0
fi
if (( $# > 1 )) || [[ $# == 1 && $1 != --without-soap && $1 != --prepare-soap && $1 != --finalize-soap && $1 != --with-science ]]; then
    echo 'Поддерживаются --without-soap, --prepare-soap, --finalize-soap и --with-science.' >&2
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
    exec "$APS_INSTALLED_PYTHON" -I "$APS_REPOSITORY/deploy/container/container_install.py" --finalize-soap
fi
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends python3 python3-venv build-essential \
    git libseccomp2 pkg-config libjsoncpp-dev ca-certificates fonts-dejavu-core
python3 -m venv "$APS_CONTAINER_STATE/bootstrap"
"$APS_CONTAINER_STATE/bootstrap/bin/python" -m pip install \
    -r "$APS_REPOSITORY/external/dependency_manifests/container-bootstrap.lock"
exec "$APS_CONTAINER_STATE/bootstrap/bin/python" "$APS_REPOSITORY/deploy/container/container_install.py" "$@"
