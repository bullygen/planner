# Этапы builder/runtime закреплены одним OCI digest. Сеть нужна только builder.
ARG PYTHON_IMAGE=docker.io/library/python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c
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
    && python scripts/dependencies.py sync \
    && python scripts/dependencies.py wheel \
    && python scripts/dependencies.py soap-adapter-wheel
# GDS берётся исключительно из собранного wheel с receipt, не из одноимённого PyPI release.
RUN mkdir -p /opt/wheels && cp build/wheels/*.whl /opt/wheels/ \
    && python -c "from pathlib import Path; Path('/tmp/pypi.lock').write_text('\n'.join(x for x in Path('external/dependency_manifests/requirements.lock').read_text().splitlines() if not x.startswith(('asc-gds==', 'asc-soap-adapter=='))))" \
    && python -m pip wheel --wheel-dir /opt/wheels -r /tmp/pypi.lock \
    && python -m pip install --no-index --find-links /opt/wheels -r external/dependency_manifests/requirements.lock \
    && python -m pip wheel --wheel-dir /opt/wheels -r external/dependency_manifests/requirements-training-cpu.lock \
    && python -m pip install --no-index --find-links /opt/wheels -r external/dependency_manifests/requirements-training-cpu.lock \
    && python -m pip wheel --wheel-dir /opt/wheels -r external/dependency_manifests/requirements-docs.lock \
    && python -m pip install --no-index --find-links /opt/wheels -r external/dependency_manifests/requirements-docs.lock \
    && python -m pip wheel --no-deps --no-build-isolation --wheel-dir /opt/wheels . \
    && python -m pip install --no-deps /opt/wheels/asc_mission_planner-*.whl \
    && python -m pip check \
    && python scripts/build_docs.py \
    && python -m pip freeze > /opt/aps/build/installed-python.lock \
    && dpkg-query -W > /opt/aps/build/installed-os.lock
# Native SOAP собирается builder-контейнером отдельно в /data и проходит certificates.
# На build stage scientific Files/libs не копируются в образ.
ENV MISSION_PLANNER_DATA=/data MPLCONFIGDIR=/tmp/matplotlib
ENTRYPOINT ["python"]

FROM ${PYTHON_IMAGE} AS runtime
ENV DEBIAN_FRONTEND=noninteractive PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    libstdc++6 libgomp1 libjsoncpp25 fonts-dejavu-core ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 planner \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /data planner
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /opt/aps/external/dependency_manifests /opt/aps/external/dependency_manifests
COPY --from=builder /opt/aps/build/installed-python.lock /opt/aps/build/installed-python.lock
COPY --from=builder /opt/aps/build/installed-os.lock /opt/aps/build/installed-os.lock
COPY --from=builder /opt/aps/build/wheels/receipts.json /opt/aps/build/wheels/receipts.json
COPY --from=builder /opt/aps/docs /opt/aps/docs
COPY --from=builder /opt/aps/build/api /opt/aps/docs/api
COPY --from=builder /opt/aps/scripts/check_runtime.py /opt/aps/check_runtime.py
ENV PATH=/opt/venv/bin:$PATH MISSION_PLANNER_DATA=/data PYTHONUNBUFFERED=1 \
    MISSION_PLANNER_SOAP_ROOT=/opt/aps/external/spacecraft/soap_runtime \
    MPLCONFIGDIR=/tmp/matplotlib XDG_CACHE_HOME=/tmp/cache
WORKDIR /data
USER 10001:10001
EXPOSE 8000
ENTRYPOINT ["mission-planner"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8000"]
