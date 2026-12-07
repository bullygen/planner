#!/usr/bin/env bash
# На хосте разработчика: получить опубликованную main и обновить имеющийся контейнер.
set -euo pipefail
container=${1:-aps}
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
engine=(docker --context default)
if ! "${engine[@]}" info >/dev/null 2>&1; then
    engine=(sudo docker --context default)
fi
id=$("${engine[@]}" inspect --type container --format '{{.Id}}' -- "$container")
stage=$(mktemp -d)
remote_stage=
cleanup() {
    if [[ -n $remote_stage ]]; then
        "${engine[@]}" exec "$id" rm -rf -- "$remote_stage" || true
    fi
    rm -rf -- "$stage"
}
trap cleanup EXIT

# Clone on the host. A full single-branch bundle also works with the initial shallow checkout.
git clone --quiet --bare --single-branch --branch main -- "$(git remote get-url origin)" "$stage/repo.git"
commit=$(git -C "$stage/repo.git" rev-parse refs/heads/main)
git -C "$stage/repo.git" bundle create "$stage/main.bundle" refs/heads/main
"${engine[@]}" start "$id" >/dev/null
endpoint=$("${engine[@]}" port "$id" 8080/tcp | awk '/^127\.0\.0\.1:/ {print; exit}')
if [[ -z $endpoint ]]; then
    echo 'У контейнера нет публикации 8080/tcp на 127.0.0.1 из инструкции установки.' >&2
    exit 1
fi
remote_stage=$("${engine[@]}" exec "$id" mktemp -d)
"${engine[@]}" cp "$stage/main.bundle" "$id:$remote_stage/main.bundle"
"${engine[@]}" exec -i -w /opt/aps "$id" bash -c \
    'exec "${APS_CONTAINER_STATE:-/opt/aps/build/container}/active/venv/bin/python" -I - "$@"' \
    update "$remote_stage/main.bundle" "$commit" "${endpoint##*:}" < "$here/container_update.py"
curl --noproxy '*' -fsS "http://$endpoint/health" | python3 -c \
    'import json, sys; sys.exit(0 if json.load(sys.stdin) == {"service":"mission-planner","status":"ok"} else "Неожиданный ответ /health")'
printf 'Запущен APS %s: http://%s/workbench/\n' "$commit" "$endpoint"
