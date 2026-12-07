#!/usr/bin/env bash
# Запуск в существующей tmux-сессии: foreground web + worker + trainer.
set -euo pipefail
APS_REPOSITORY=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
APS_CONTAINER_STATE=${APS_CONTAINER_STATE:-"$APS_REPOSITORY/build/container"}
APS_SERVICE_PYTHON="$APS_CONTAINER_STATE/active/venv/bin/python"
if [[ ${1:-} == --update ]]; then
    shift
    revision=$(git -C "$APS_REPOSITORY" rev-parse --verify HEAD)
    if ! git -C "$APS_REPOSITORY" diff --quiet HEAD --; then
        echo 'Сохраните локальные изменения отслеживаемых файлов перед запуском ревизии.' >&2
        exit 1
    fi
    current_release() {
        local receipt="$APS_CONTAINER_STATE/active/installation.json"
        [[ -x $APS_SERVICE_PYTHON && -f $receipt ]] &&
            "$APS_SERVICE_PYTHON" -I -c '
import json, sys
with open(sys.argv[1]) as stream:
    release = json.load(stream)
sys.exit(0 if release.get("science") and release.get("source_commit") == sys.argv[2] else 1)
' "$receipt" "$revision"
    }
    if ! current_release; then
        bash "$APS_REPOSITORY/deploy/container-install.sh" --with-science
        current_release || { echo "Активная установка не подтверждает $revision" >&2; exit 1; }
    fi
    echo "Запуск ревизии APS $revision"
fi
if [[ ! -x $APS_SERVICE_PYTHON ]]; then
    printf 'Исполняемая среда APS недоступна: %s\n' "$APS_SERVICE_PYTHON" >&2
    echo 'Для полной установки выполните bash deploy/container-install.sh --with-science внутри контейнера.' >&2
    echo 'Для базовой установки выполните bash deploy/container-install.sh.' >&2
    exit 2
fi
exec "$APS_SERVICE_PYTHON" -I "$APS_REPOSITORY/deploy/container_service.py" \
    --state-root "$APS_CONTAINER_STATE" "$@"
