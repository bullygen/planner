FROM ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391 AS editor
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3-venv git ca-certificates libjsoncpp25 libgomp1 && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 aps && useradd --uid 10001 --gid 10001 --home-dir /workspace/home --no-create-home --shell /bin/bash aps \
    && python3 -m venv /opt/venv
COPY wheels/ /tmp/wheels/
RUN /opt/venv/bin/python -m pip install --no-index --find-links=/tmp/wheels /tmp/wheels/aps_app-*.whl \
    && /opt/venv/bin/python -m pip check && rm -rf /tmp/wheels
COPY code-server.tar.gz /tmp/
COPY runtime.json /tmp/
RUN python3 -c "import json, hashlib; r=json.load(open('/tmp/runtime.json')); f=open('/tmp/code-server.tar.gz','rb'); assert hashlib.file_digest(f,'sha256').hexdigest()==r['sha256']" \
    && mkdir -p /opt/aps/ide/code-server && tar -xzf /tmp/code-server.tar.gz --strip-components=1 -C /opt/aps/ide/code-server \
    && rm -f /tmp/code-server.tar.gz /tmp/runtime.json
COPY extension/ /opt/aps/ide/extensions/aps.aps-workspace/
RUN /opt/aps/ide/code-server/bin/code-server --user-data-dir=/tmp/code-data --extensions-dir=/opt/aps/ide/extensions --list-extensions \
    | grep -Fx aps.aps-workspace && rm -rf /tmp/code-data /root/.config /root/.local
ENV HOME=/workspace/home PATH=/opt/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
USER 10001:10001
WORKDIR /workspace
ENTRYPOINT ["/opt/venv/bin/python", "-I", "-m", "aps_app.workspaces.entrypoint"]
