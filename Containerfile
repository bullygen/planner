# Этапы builder/runtime закреплены одним OCI digest. Сеть нужна только builder.
ARG PYTHON_IMAGE=docker.io/library/python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c
ARG APS_WORKSPACE_BASE=app-runtime
FROM ${PYTHON_IMAGE} AS builder
ARG BUILD_JOBS=2
ARG APS_BUILD_GIT_COMMIT
ENV APS_BUILD_GIT_COMMIT=${APS_BUILD_GIT_COMMIT}
ENV DEBIAN_FRONTEND=noninteractive PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
ENV CMAKE_BUILD_PARALLEL_LEVEL=${BUILD_JOBS} MAKEFLAGS=-j${BUILD_JOBS} OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential cmake git openssh-client pkg-config libjsoncpp-dev ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /opt/aps
COPY . .
RUN python -m pip install -r external/dependency_manifests/requirements-build.lock \
    && python scripts/planner/dependencies.py sync \
    && python scripts/planner/dependencies.py wheel \
    && python scripts/planner/dependencies.py soap-adapter-wheel
# GDS берётся исключительно из собранного wheel с receipt, не из одноимённого PyPI release.
RUN mkdir -p /opt/wheels && cp build/wheels/*.whl /opt/wheels/ \
    && python -c "from pathlib import Path; Path('/tmp/pypi.lock').write_text('\n'.join(x for x in Path('external/dependency_manifests/requirements.lock').read_text().splitlines() if not x.startswith(('asc-gds==', 'asc-soap-adapter=='))))" \
    && python -m pip wheel --wheel-dir /opt/wheels -r /tmp/pypi.lock \
    && python -m pip install --no-index --find-links /opt/wheels -r external/dependency_manifests/requirements.lock \
    && python -m pip wheel --no-deps --wheel-dir /opt/wheels -r external/dependency_manifests/requirements-app.lock \
    && python -m pip install --no-index --find-links /opt/wheels -r external/dependency_manifests/requirements-app.lock \
    && python -m pip wheel --wheel-dir /opt/wheels -r external/dependency_manifests/requirements-training-cpu.lock \
    && python -m pip install --no-index --find-links /opt/wheels -r external/dependency_manifests/requirements-training-cpu.lock \
    && python -m pip wheel --no-deps --no-build-isolation --wheel-dir /opt/wheels . \
    && python -m pip install --no-deps /opt/wheels/asc_mission_planner-*.whl \
    && python scripts/app/build_image_web.py --manual /opt/aps/build/manual \
    && python -m pip wheel --no-deps --no-build-isolation --wheel-dir /opt/wheels ./src/app \
    && python -m pip install --no-deps /opt/wheels/aps_app-*.whl \
    && python -m pip check \
    && python -m pip freeze > /opt/aps/build/installed-python.lock \
    && dpkg-query -W > /opt/aps/build/installed-os.lock
# Нативная установка SOAP подготавливается отдельно от образа приложения.
# Научные входные файлы в образ не включаются.
ENV MISSION_PLANNER_DATA=/data MPLCONFIGDIR=/tmp/matplotlib
ENTRYPOINT ["python"]

FROM builder AS workspace-builder
RUN python scripts/app/build_workspace_image.py --output /opt/aps/workspace-payload

FROM builder AS science-builder
RUN python scripts/planner/dependencies.py sync --with-science \
    && python scripts/planner/dependencies.py ariadna-wheel \
    && mkdir /opt/science-wheels \
    && cp build/wheels/asc_ariadna_runtime-*.whl build/wheels/ariadna-receipt.json /opt/science-wheels/ \
    && python -m pip wheel --no-build-isolation --no-deps --wheel-dir /opt/science-wheels external/learning/decision_transformer \
    && python -m pip download --only-binary=:all: --no-deps --dest /opt/science-wheels \
        -r external/learning/decision_transformer/requirements-extra.lock

FROM science-builder AS native-builder
# The operator mounts only the certification tables, read-only, during this build.
RUN test -r /data/projects/model-inputs/models/soap/Files/de440.bsp \
    && python scripts/planner/dependencies.py soap --data-root /data --soap-root /opt/aps/external/spacecraft/soap_runtime \
    && python -c "from soap_adapter import SoapAdapter; s=SoapAdapter(root='/opt/aps/external/spacecraft/soap_runtime', data_root='/data/projects/model-inputs/models/soap').status(); assert s['runtime']['ok'] and s['active']['certified']" \
    && chmod -R a+rX,go-w /opt/aps/external/spacecraft/soap_runtime

FROM ${PYTHON_IMAGE} AS app-runtime
ENV DEBIAN_FRONTEND=noninteractive PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    libstdc++6 libgomp1 libjsoncpp25 fonts-dejavu-core ca-certificates git \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 planner \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /data planner
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /opt/aps/external/dependency_manifests /opt/aps/external/dependency_manifests
COPY --from=builder /opt/aps/build/installed-python.lock /opt/aps/build/installed-python.lock
COPY --from=builder /opt/aps/build/installed-os.lock /opt/aps/build/installed-os.lock
COPY --from=builder /opt/aps/build/wheels/receipts.json /opt/aps/build/wheels/receipts.json
COPY --from=builder /opt/aps/build/manual /opt/aps/docs
COPY --from=builder /opt/aps/scripts/app/check_runtime.py /opt/aps/scripts/app/check_runtime.py
COPY --from=builder /opt/aps/scripts/checks/installed.py /opt/aps/scripts/checks/installed.py
RUN ln -s scripts/app/check_runtime.py /opt/aps/check_runtime.py
ENV PATH=/opt/venv/bin:$PATH MISSION_PLANNER_DATA=/data PYTHONUNBUFFERED=1 \
    MISSION_PLANNER_DOCS_ROOT=/opt/aps/docs \
    MISSION_PLANNER_SOAP_ROOT=/opt/aps/external/spacecraft/soap_runtime \
    MPLCONFIGDIR=/tmp/matplotlib XDG_CACHE_HOME=/tmp/cache
WORKDIR /data
USER 10001:10001
EXPOSE 8000
ENTRYPOINT ["mission-planner"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8000"]

FROM app-runtime AS science-runtime
USER root
COPY --from=science-builder /opt/science-wheels /opt/aps/science-wheels
RUN python -m pip install --no-index --find-links /opt/aps/science-wheels \
        /opt/aps/science-wheels/asc_ariadna_runtime-*.whl /opt/aps/science-wheels/asc_aps_decision_transformer-*.whl \
    && python -m pip check \
    && python -I -c "import ariadna, ariadna_data, aps_decision_transformer; from transformers import DecisionTransformerModel" \
    && python -m pip freeze > /opt/aps/build/installed-python.lock
USER 10001:10001

FROM science-runtime AS native-science-runtime
COPY --from=native-builder /opt/aps/external/spacecraft/soap_runtime /opt/aps/external/spacecraft/soap_runtime
RUN python -I -c "from tempfile import TemporaryDirectory; from soap_adapter import SoapAdapter; t=TemporaryDirectory(); s=SoapAdapter(root='/opt/aps/external/spacecraft/soap_runtime',data_root=t.name).status(); assert s['runtime']['ok'] and s['active']['certified']"

FROM ${APS_WORKSPACE_BASE} AS workspace
COPY --from=workspace-builder /opt/aps/workspace-payload /opt/aps/ide
WORKDIR /workspace
ENTRYPOINT ["/opt/aps/ide/code-server/bin/code-server"]
CMD ["--auth", "none", "--socket", "/run/aps-ide/ide.sock", "--socket-mode", "0600", "--disable-telemetry", "--disable-update-check", "--user-data-dir", "/workspace/.aps/ide", "--extensions-dir", "/opt/aps/ide/extensions", "/workspace"]

FROM app-runtime AS runtime
