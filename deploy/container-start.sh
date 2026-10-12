#!/usr/bin/env bash
# Запуск в существующей tmux-сессии: foreground web + worker + trainer.
set -euo pipefail
APS_REPOSITORY=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
APS_CONTAINER_STATE=${APS_CONTAINER_STATE:-"$APS_REPOSITORY/build/container"}
APS_SERVICE_PYTHON="$APS_CONTAINER_STATE/active/venv/bin/python"
if [[ ! -x $APS_SERVICE_PYTHON ]]; then
    echo 'Сначала выполните bash deploy/container-install.sh внутри этого контейнера.' >&2
    exit 2
fi
exec "$APS_SERVICE_PYTHON" -I "$APS_REPOSITORY/deploy/container_service.py" \
    --state-root "$APS_CONTAINER_STATE" "$@"
