#!/usr/bin/env bash
# Выполните на хосте Docker при установке и обновлении APS. Код редактора и его учётные данные изолированы по workspace.
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
engine=(docker --context default)
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --build-only ) ]]; then
    echo 'Использование: bash deploy/docker-ide-setup.sh [--build-only]' >&2
    exit 2
fi
# Берём только wheel установленных пакетов из активной поставки. Ключей и проектов в wheelhouse нет.
revision=$("${engine[@]}" exec -w /opt/aps aps build/container/active/venv/bin/python -I -c \
    'import json; print(json.load(open("build/container/active/installation.json"))["source_commit"])')
[[ $revision =~ ^[0-9a-f]{40}$ ]]
# При повторном запуске используем тот же проверенный образ; правки расширения или Dockerfile требуют пересборки.
recipe=$(cd "$repo" && sha256sum deploy/ide.Dockerfile src/app/ide_extension/{*.cjs,package.json,runtime.json,LICENSE.txt,README.md} | sha256sum | cut -c1-12)
tag="aps-local-workspace:${revision}-${recipe}"
if ! "${engine[@]}" image inspect "$tag" >/dev/null 2>&1; then
    stage=$(mktemp -d)
    trap 'rm -rf -- "$stage"' EXIT
    pin="$repo/src/app/ide_extension/runtime.json"
    url=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["url"])' "$pin")
    sha=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["sha256"])' "$pin")
    archive="$repo/build/tools/archives/${url##*/}"
    if [[ -f $archive ]]; then
        cp --reflink=auto "$archive" "$stage/code-server.tar.gz"
    else
        curl --fail --location --retry 3 "$url" -o "$stage/code-server.tar.gz"
    fi
    (cd "$stage" && printf '%s  code-server.tar.gz\n' "$sha" | sha256sum -c -)
    mkdir "$stage/wheels" "$stage/extension"
    "${engine[@]}" cp aps:/opt/aps/build/container/active/wheels/. "$stage/wheels/"
    cp "$pin" "$stage/runtime.json"
    cp "$repo"/src/app/ide_extension/{*.cjs,package.json,README.md,LICENSE.txt} "$stage/extension/"
    cp "$repo/deploy/ide.Dockerfile" "$stage/Dockerfile"
    "${engine[@]}" build --tag "$tag" "$stage"
fi
image=$("${engine[@]}" image inspect "$tag" --format '{{.Id}}')
[[ $image =~ ^sha256:[0-9a-f]{64}$ ]]
if [[ ${1:-} == --build-only ]]; then
    echo "$image"
    exit 0
fi
if ! "${engine[@]}" network inspect aps-editors >/dev/null 2>&1; then
    "${engine[@]}" network create --internal --driver bridge aps-editors
fi
[[ $("${engine[@]}" network inspect aps-editors --format '{{.Internal}} {{.Driver}}') == 'true bridge' ]] || {
    echo 'Сеть aps-editors должна быть внутренней сетью bridge.' >&2; exit 1;
}
aliases=$("${engine[@]}" inspect aps --format '{{json .NetworkSettings.Networks}}')
if ! python3 -c 'import json,sys; sys.exit("aps-editors" not in json.load(sys.stdin))' <<< "$aliases"; then
    "${engine[@]}" network connect --alias aps.localhost aps-editors aps
fi
"${engine[@]}" inspect aps --format '{{json .NetworkSettings.Networks}}' | python3 -c \
    'import json,sys; assert "aps.localhost" in json.load(sys.stdin)["aps-editors"]["Aliases"], "Отсутствует DNS alias aps.localhost"'
install -D -m 755 "$repo/deploy/docker-ide-host.py" "$HOME/.local/share/aps-docker-ide/docker-ide-host.py"
unit="$HOME/.config/systemd/user/aps-docker-ide.service"
mkdir -p "$(dirname "$unit")"
cat > "$unit" <<UNIT
[Unit]
Description=APS local Docker IDE operator
[Service]
Type=simple
ExecStart=/usr/bin/python3 -I "%h/.local/share/aps-docker-ide/docker-ide-host.py" --image $image
Restart=on-failure
RestartSec=3
[Install]
WantedBy=default.target
UNIT
"${engine[@]}" exec -w /opt/aps aps build/container/active/venv/bin/python -I -m aps_app.workspaces.docker_bridge configure --port 8080
systemctl --user daemon-reload
systemctl --user enable aps-docker-ide.service
systemctl --user restart aps-docker-ide.service
systemctl --user is-active aps-docker-ide.service
