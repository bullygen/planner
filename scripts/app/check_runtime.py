"""Проверка установленного wheel и HTTP без расчётов, сети и рабочих данных.

Запускать через python -I: исходный checkout и PYTHONPATH не участвуют в импорте.
В deploy проверяется именно runtime image до остановки работающего сервиса.
"""

import argparse
import importlib
import json
import os
import sys
import tempfile
from importlib import metadata
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.checks.installed import installed_files

__all__ = ['check', 'installed_files', 'metadata']


def check(docs_root=None, *, expected_revision=None):
    """Проверить установленный конструктор, доменные плагины, UI и HTTP."""
    if not sys.flags.isolated:
        raise RuntimeError("Проверка требует python -I без исходников в sys.path")
    version, files = installed_files("asc-mission-planner")
    app_version, app_files = installed_files("aps-app")
    modules = ('planner', 'aps_app.adapters.web.api', 'aps_app.adapters.cli',
               'aps_app.jobs.worker', 'aps_app.jobs.scenario_runner')
    for name in modules:
        module = importlib.import_module(name)
        if Path(module.__file__).resolve() not in (app_files if name.startswith('aps_app') else files):
            raise RuntimeError(f"Импорт вне проверенного wheel: {name}")
    package = Path(sys.modules['planner'].__file__).resolve().parent
    import aps_app
    app_package = Path(aps_app.__file__).resolve().parent
    from planner.runtime.source_version import source_version
    planner_source = source_version()
    if expected_revision is not None and planner_source['git_commit'] != expected_revision:
        raise RuntimeError('planner dependency revision differs from the explicitly requested revision')
    from aps_app.jobs.environment import executor_manifest
    application_source = executor_manifest()
    from aps_app.adapters.web.api import create_app
    from fastapi.testclient import TestClient
    from sqlalchemy import URL

    docs_environment = {"MISSION_PLANNER_DOCS_ROOT": str(docs_root.resolve())} if docs_root is not None else {}
    with tempfile.TemporaryDirectory(prefix="aps-runtime-check-") as temporary, patch.dict(os.environ, {
        **docs_environment, "MISSION_PLANNER_DATA": temporary,
        "APS_DATABASE_URL": str(URL.create("sqlite", database=str(Path(temporary) / "aps.sqlite"))),
    }):
        app = create_app(temporary, authentication_mode="password", allow_insecure_lan=True, allowed_hosts=["testserver"])
        app.state.auth.create_user("runtime-check", "temporary-local-check-password", "admin", bootstrap=True)
        with TestClient(app) as client:
            response = client.get("/health")
            if response.status_code != 200 or response.json() != {"service": "mission-planner", "status": "ok"}:
                raise RuntimeError("HTTP health не подтвердил идентичность приложения")
            if client.get("/api/catalogue").status_code != 401:
                raise RuntimeError("Каталог должен требовать входа")
            redirect = client.get('/', follow_redirects=False)
            if redirect.status_code != 307 or redirect.headers.get('location') != '/workbench/':
                raise RuntimeError('Корень приложения должен открывать единственную React-оболочку')
            if any(path.is_relative_to(app_package / 'legacy_views') or path.is_relative_to(app_package / 'ui') for path in app_files):
                raise RuntimeError('Устаревшая оболочка попала в wheel')
            for route, relative in (("/workbench/", "web_assets/index.html"),):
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
                if (docs_root / 'guide/docs/app/index.html').is_file():
                    pages = ('index.html', 'guide/docs/app/index.html', 'guide/docs/app/deployment/CONTAINER.html',
                             'guide/docs/planner/external_modules/GDS.html', 'guide/docs/planner/external_modules/SOAP.html')
                else:
                    pages = ('index.html', 'manual/README.html', 'manual/docs/app/deployment/CONTAINER.html',
                             'manual/docs/planner/external_modules/GDS.html', 'manual/docs/planner/external_modules/SOAP.html')
                for page in pages:
                    response = client.get("/reference/" + page)
                    if response.status_code != 200 or "unsafe-inline" in response.headers["content-security-policy"]:
                        raise RuntimeError(f"Недоступна автономная справка: {page}")
            if client.get("/api/projects").json() != []:
                raise RuntimeError("Проверка должна использовать пустое временное хранилище")
    return {'schema': 'installed-app-runtime-check-1.0', 'status': 'passed', 'package_version': version,
            'app_version': app_version, 'app_files_verified': len(app_files),
            'application_source': application_source, 'planner_source': planner_source,
            'package_root': str(package), 'wheel_files_verified': len(files),
            'configuration_entries': len(entries), 'engines': len(engines),
            'docs_checked': docs_root is not None, 'scientific_jobs_started': 0}



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docs-root", type=Path)
    parser.add_argument("--expected-planner-revision", "--expected-revision", dest="expected_revision",
                        help="Optional planner dependency revision; independent of the application revision")
    arguments = parser.parse_args()
    print(json.dumps(check(arguments.docs_root, expected_revision=arguments.expected_revision), ensure_ascii=False, indent=2))
