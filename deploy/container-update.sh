#!/usr/bin/env bash
# Выполняется внутри существующего контейнера APS.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
state=${APS_CONTAINER_STATE:-"$PWD/build/container"}
if [[ ! -x "$state/active/venv/bin/python" ]]; then
    echo '2309_CONTAINER_RUNTIME_MISSING: Для обновления нужна действующая установка APS. Проверьте APS_CONTAINER_STATE.' >&2
    exit 1
fi
exec "$state/active/venv/bin/python" -I deploy/container/container_update.py "$@"
