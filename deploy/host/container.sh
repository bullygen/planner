#!/usr/bin/env bash
# The PPWMS experiment already has a checkout. This helper is for standalone hosts.
set -euo pipefail

usage() {
    echo '2299_CONTAINER_HOST_ARGUMENTS: bash deploy/host/container.sh docker|podman create|start|stop|update [имя контейнера]' >&2
    exit 2
}

(( $# == 2 || $# == 3 )) || usage
name=${3:-aps}
[[ $name =~ ^[[:alnum:]][[:alnum:]_.-]*$ ]] || usage
case "$1" in
    docker) engine=(docker --context default) ;;
    podman) engine=(podman) ;;
    *) usage ;;
esac
repo=/opt/aps
bundle=$repo/.git/aps-source.bundle

# Copy only committed history. Neither Git credentials nor the host checkout are mounted.
transfer() {
    local root
    root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
    git -C "$root" bundle create - refs/heads/main |
        "${engine[@]}" exec -i -w "$repo" "$name" bash -ec '
            tmp=$(mktemp .git/source.XXXXXX)
            trap "rm -f -- $tmp" EXIT
            cat > "$tmp"
            git bundle verify "$tmp"
            mv "$tmp" .git/aps-source.bundle
        '
}

case "$2" in
    create)
        "${engine[@]}" run -d --name "$name" -w "$repo" -p 127.0.0.1:8080:8080 \
            -v "$name-install:$repo" -v "$name-data:$repo/build/aps" \
            docker.io/library/ubuntu:24.04 sleep infinity
        "${engine[@]}" exec -w "$repo" "$name" bash -ec '
            test ! -e .git || { echo "2319_CONTAINER_VOLUME_OCCUPIED: В томе уже есть APS. Используйте update." >&2; exit 1; }
            apt-get update
            apt-get install -y --no-install-recommends git ca-certificates
            git init -b main .
            git remote add origin "$1"
        ' bash "$bundle"
        transfer
        "${engine[@]}" exec -w "$repo" "$name" bash -ec '
            git pull --ff-only origin main
            rm -f -- "$1"
        ' bash "$bundle"
        exec "${engine[@]}" exec -w "$repo" "$name" bash deploy/container-install.sh
        ;;
    start)
        "${engine[@]}" start "$name" >/dev/null
        exec "${engine[@]}" exec -w "$repo" "$name" bash deploy/container-start.sh --public-host 127.0.0.1
        ;;
    stop)
        "${engine[@]}" exec -w "$repo" "$name" bash deploy/container-stop.sh
        exec "${engine[@]}" stop "$name"
        ;;
    update)
        id=$("${engine[@]}" inspect --type container --format '{{.Id}}' -- "$name")
        "${engine[@]}" start "$id" >/dev/null
        endpoint=$("${engine[@]}" port "$id" 8080/tcp | awk '/^127\.0\.0\.1:/ {print; exit}')
        if [[ -z $endpoint ]]; then
            echo '2306_CONTAINER_PORT_UNPUBLISHED: У контейнера нет публикации 8080/tcp на 127.0.0.1 из инструкции установки.' >&2
            exit 1
        fi
        origin=$("${engine[@]}" exec -w "$repo" "$id" git remote get-url origin)
        if [[ $origin == "$bundle" ]]; then
            name=$id
            transfer
            trap '"${engine[@]}" exec "$id" rm -f -- "$bundle"' EXIT
        fi
        "${engine[@]}" exec -w "$repo" "$id" bash deploy/container-update.sh "${endpoint##*:}"
        response=$(curl --noproxy '*' -fsS "http://$endpoint/health")
        case $(tr -d '[:space:]' <<< "$response") in
            '{"service":"mission-planner","status":"ok"}'|'{"status":"ok","service":"mission-planner"}') ;;
            *) echo '2298_CONTAINER_HEALTH_IDENTITY: Неожиданный ответ /health опубликованного APS.' >&2; exit 1 ;;
        esac
        printf 'Workbench: http://%s/workbench/\n' "$endpoint"
        ;;
    *) usage ;;
esac
