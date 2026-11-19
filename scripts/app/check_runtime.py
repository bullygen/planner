"""Проверка установленного wheel и HTTP без расчётов, сети и рабочих данных.

Запускать через python -I: исходный checkout и PYTHONPATH не участвуют в импорте.
В deploy проверяется именно runtime image до остановки работающего сервиса.
"""

import argparse
import base64
import csv
import hashlib
import importlib
from importlib import metadata
import json
from io import StringIO
import os
from pathlib import Path, PurePosixPath
import sys
import tempfile


def installed_files(name):
    """Проверить RECORD wheel; editable install не является доказательством сборки."""
    distribution = metadata.distribution(name)
    paths = set()
    # Некоторые реализации metadata.files отфильтровывают исчезнувшие файлы.
    # Читаем сам RECORD, иначе потеря отдельного asset могла бы остаться незамеченной.
    for relative, checksum, _size in csv.reader(StringIO(distribution.read_text("RECORD") or "")):
        item = PurePosixPath(relative)
        if item.parts[0] not in {"planner", "aps_app", "gds", "soap_adapter"}:
            continue
        path = Path(distribution.locate_file(item)).resolve()
        if not checksum:
            # pip добавляет .pyc без hashes; они не составляют содержимое wheel.
            if path.suffix == ".pyc":
                continue
            raise RuntimeError(f"Нет RECORD hash: {item}")
        algorithm, expected = checksum.split("=", 1)
        with path.open("rb") as stream:
            value = hashlib.file_digest(stream, algorithm).digest()
        if base64.urlsafe_b64encode(value).rstrip(b"=").decode() != expected:
            raise RuntimeError(f"Содержимое установленного wheel изменилось: {item}")
        paths.add(path)
    if not paths:
        raise RuntimeError(f"Нет файлов wheel {name}; editable/source import недопустим")
    return distribution.version, paths


def check(docs_root=None, *, expected_revision=None):
    """Проверить установленный конструктор, доменные плагины, UI и HTTP."""
    if not sys.flags.isolated:
        raise RuntimeError("Проверка требует python -I без исходников в sys.path")
    version, files = installed_files("asc-mission-planner")
    app_version, app_files = installed_files("aps-app")
    gds_version, gds_files = installed_files("asc-gds")
    soap_version, soap_files = installed_files("asc-soap-adapter")
    import soap_adapter
    if Path(soap_adapter.__file__).resolve() not in soap_files:
        raise RuntimeError("SoapAdapter импортирован вне проверенного wheel")
    modules = ("planner", "aps_app.adapters.web.api",
               "aps_app.adapters.cli", "aps_app.jobs.worker",
               "planner.plugins.twin.spacecraft._resource_core",
               "planner.domain.configuration_help", "planner.runtime.pipelines",
               "planner.plugins.outer.windows", "planner.plugins.scheduler.windows",
               "aps_app.jobs.scenario_runner")
    for name in modules:
        module = importlib.import_module(name)
        if Path(module.__file__).resolve() not in (app_files if name.startswith('aps_app') else files):
            raise RuntimeError(f"Импорт вне проверенного wheel: {name}")
    import gds
    import gds._core
    if Path(gds._core.__file__).resolve() not in gds_files:
        raise RuntimeError("Native GDS импортирован вне проверенного wheel")
    required = {"search_statistics": 1, "schedule_validator": 1, "placement_suitability": 1,
                "duration_context": 1, "network_weights": 2, "initial_assignment": 1,
                "empty_domain_error": 1, "run_diagnostics": 1, "comparison_policy": 1}
    capabilities = gds.capabilities()
    if not all(callable(getattr(gds.CompiledProblem, name, None))
               for name in ('evaluate_summary', 'domain_columns', 'placement', 'cache_memory')):
        raise RuntimeError('GDS не предоставляет компактный Python API версии 0.3.0')
    if gds.API_VERSION != 2 or any(capabilities.get(key, 0) < value for key, value in required.items()):
        raise RuntimeError("GDS не предоставляет требуемые публичные контракты API 2")
    package = Path(sys.modules["planner"].__file__).resolve().parent
    import aps_app
    app_package = Path(aps_app.__file__).resolve().parent
    if (package / 'scenarios').exists():
        raise RuntimeError('Wheel содержит удалённую сценарную обвязку')
    if (package / 'plugins/twin/spacecraft/navigator_profiles.py').exists():
        raise RuntimeError('Wheel содержит удалённые аппаратные пресеты')
    if list((package / 'plugins/experiment').rglob('*-plan-result-*.schema.json')):
        raise RuntimeError('Wheel содержит схемы отчётов конкретных опытов')
    for retired in ('plugins/science/spacecraft/spacecraft_mission.py',
                    'plugins/scheduler/spacecraft/spacecraft_sessions.py',
                    'plugins/twin/spacecraft/spacecraft_post_cryo.py'):
        if (package / retired).exists():
            raise RuntimeError('Wheel содержит удалённый сценарный исполнитель: ' + retired)
    from planner.plugins.builtin import application_plugin
    builtin = application_plugin()
    if builtin.examples or builtin.operation_defaults:
        raise RuntimeError('Встроенный конструктор не должен подставлять учебные конфигурации')
    from planner.runtime.source_version import source_version
    application_source = source_version()
    if package / 'data/build-source.json' not in files:
        raise RuntimeError('Wheel не содержит паспорт происхождения сборки')
    if expected_revision is not None and application_source['git_commit'] != expected_revision:
        raise RuntimeError('Git commit установленного wheel не совпадает с deploy revision')
    lock = json.loads((package / "data/sources.lock.json").read_text())
    if gds_version != lock["repositories"]["gds"]["package_version"]:
        raise RuntimeError("Установленная версия GDS не соответствует source lock")
    if docs_root is not None:
        os.environ["MISSION_PLANNER_DOCS_ROOT"] = str(docs_root.resolve())

    from fastapi.testclient import TestClient
    from aps_app.adapters.web.api import create_app

    with tempfile.TemporaryDirectory(prefix="aps-runtime-check-") as temporary:
        os.environ["MISSION_PLANNER_DATA"] = temporary
        app = create_app(temporary, allow_insecure_lan=True, allowed_hosts=["testserver"])
        app.state.auth.create_user("runtime-check", "temporary-local-check-password", "admin", bootstrap=True)
        with TestClient(app) as client:
            response = client.get("/health")
            if response.status_code != 200 or response.json() != {"service": "mission-planner", "status": "ok"}:
                raise RuntimeError("HTTP health не подтвердил идентичность приложения")
            if client.get("/api/catalogue").status_code != 401:
                raise RuntimeError("Каталог должен требовать входа")
            for route, relative in (("/", "ui/index.html"), ("/static/app.js", "ui/app.js"),
                                    ("/static/configuration_help.js", "ui/configuration_help.js"),
                                    ("/static/configuration_editor.js", "ui/configuration_editor.js")):
                response = client.get(route)
                target = app_package / relative
                if target not in app_files or response.status_code != 200 or response.content != target.read_bytes():
                    raise RuntimeError(f"UI не соответствует wheel: {route}")
            response = client.post("/api/session/login", json={"username": "runtime-check", "password": "temporary-local-check-password"})
            if response.status_code != 200:
                raise RuntimeError("Не удалось войти в временный HTTP экземпляр")
            response = client.get("/api/catalogue")
            if response.status_code != 200:
                raise RuntimeError("Не удалось получить каталог MSB")
            catalogue = response.json()
            entries = catalogue["configuration_help"]["entries"]
            engines = catalogue["engines"]
            if not entries or not engines or any(not item["scenarios"] for item in engines):
                raise RuntimeError("Неполный каталог справки или доменных плагинов")
            if not {'run_pipeline', 'run_training_pipeline'} <= set(catalogue['public_operations']):
                raise RuntimeError('Нет общих операций пользовательского графа')
            if docs_root is not None:
                for page in ("index.html", "manual/README.html", "manual/docs/app/deployment/CONTAINER.html",
                             "manual/docs/planner/external_modules/GDS.html", "manual/docs/planner/external_modules/SOAP.html"):
                    response = client.get("/reference/" + page)
                    if response.status_code != 200 or "unsafe-inline" in response.headers["content-security-policy"]:
                        raise RuntimeError(f"Недоступна автономная справка: {page}")
            if client.get("/api/projects").json() != []:
                raise RuntimeError("Проверка должна использовать пустое временное хранилище")
    return {"schema": "installed-runtime-check-1.0", "status": "passed", "package_version": version,
            "app_version": app_version, "app_files_verified": len(app_files),
            "application_source": application_source,
            "gds_version": gds_version, "package_root": str(package), "wheel_files_verified": len(files),
            "gds_files_verified": len(gds_files), "soap_adapter_version": soap_version, "soap_files_verified": len(soap_files), "configuration_entries": len(entries), "engines": len(engines),
            "docs_checked": docs_root is not None, "scientific_jobs_started": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docs-root", type=Path)
    parser.add_argument("--expected-revision")
    arguments = parser.parse_args()
    print(json.dumps(check(arguments.docs_root, expected_revision=arguments.expected_revision), ensure_ascii=False, indent=2))
