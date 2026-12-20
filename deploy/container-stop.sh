#!/usr/bin/env bash
# Остановить службу APS внутри контейнера; контейнер продолжает работать.
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
state=${APS_CONTAINER_STATE:-"$repo/build/container"}
if [[ $# != 0 ]]; then
    echo '2315_CONTAINER_STOP_ARGUMENTS: Использование: bash deploy/container-stop.sh' >&2
    exit 2
fi
if [[ -d "$state" ]]; then
    # Keep an external stop out of the interval between the updater's own stop and start.
    exec 8>>"$state/docker-update.lock"
    flock -s -n 8 || { echo '2317_CONTAINER_UPDATE_BUSY: Идёт обновление APS. Дождитесь его завершения.' >&2; exit 1; }
fi
if [[ ! -e "$state/service.lock" ]] || flock -n "$state/service.lock" true; then
    echo 'Служба APS уже остановлена.'
    exit 0
fi
APS_CONTAINER_STATE=$(cd -- "$state" && pwd)
export APS_CONTAINER_STATE
python="$APS_CONTAINER_STATE/active/venv/bin/python"
if [[ ! -x "$python" ]]; then
    echo '2300_CONTAINER_INSTALL_BUSY: Установка APS занята. Дождитесь её завершения.' >&2
    exit 1
fi
cd -- "$repo"
exec "$python" -I deploy/container/container_update.py --stop
