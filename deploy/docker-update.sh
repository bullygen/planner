#!/usr/bin/env bash
# На рабочей машине: обновить APS в уже созданном контейнере.
set -euo pipefail
container=${1:-aps}
engine=(docker --context default)
if ! "${engine[@]}" info >/dev/null 2>&1; then
    engine=(sudo docker --context default)
fi
id=$("${engine[@]}" inspect --type container --format '{{.Id}}' -- "$container")
"${engine[@]}" start "$id" >/dev/null
endpoint=$("${engine[@]}" port "$id" 8080/tcp | awk '/^127\.0\.0\.1:/ {print; exit}')
if [[ -z $endpoint ]]; then
    echo 'У контейнера нет публикации 8080/tcp на 127.0.0.1 из инструкции установки.' >&2
    exit 1
fi
"${engine[@]}" exec -w /opt/aps "$id" bash deploy/container-update.sh "${endpoint##*:}"
response=$(curl --noproxy '*' -fsS "http://$endpoint/health")
case $(tr -d '[:space:]' <<< "$response") in
    '{"service":"mission-planner","status":"ok"}'|'{"status":"ok","service":"mission-planner"}') ;;
    *) echo 'Неожиданный ответ /health опубликованного APS.' >&2; exit 1 ;;
esac
printf 'Workbench: http://%s/workbench/\n' "$endpoint"
