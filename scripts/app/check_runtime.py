"""Проверка установленного wheel и HTTP без расчётов, сети и рабочих данных.

Запускать через python -I: исходный checkout и PYTHONPATH не участвуют в импорте.
В deploy проверяется именно runtime image до остановки работающего сервиса.
"""

import argparse
import importlib
import json
import os
import re
import sys
import tempfile
from importlib import metadata
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.checks.installed import installed_files

__all__ = ['check', 'installed_files', 'metadata']


def check(*, expected_revision=None):
    """Проверить установленный конструктор, доменные плагины, UI и HTTP."""
    if not sys.flags.isolated:
        raise RuntimeError("2484_CHECK_ISOLATION_REQUIRED: Проверка требует python -I без исходников в sys.path")
    version, files = installed_files("asc-mission-planner")
    app_version, app_files = installed_files("aps-app")
    modules = ('planner', 'aps_app.adapters.web.api', 'aps_app.adapters.cli',
               'aps_app.jobs.worker')
    for name in modules:
        module = importlib.import_module(name)
        if Path(module.__file__).resolve() not in (app_files if name.startswith('aps_app') else files):
            raise RuntimeError(f"2483_CHECK_IMPORT_SOURCE: Импорт вне проверенного wheel: {name}")
    package = Path(sys.modules['planner'].__file__).resolve().parent
    import aps_app
    app_package = Path(aps_app.__file__).resolve().parent
    from planner.runtime.source_version import source_version
    planner_source = source_version()
    if expected_revision is not None and planner_source['git_commit'] != expected_revision:
        raise RuntimeError('2491_CHECK_PLANNER_REVISION: planner dependency revision differs from the explicitly requested revision')
    from aps_app.jobs.execution.environment import executor_manifest
    application_source = executor_manifest()
    from aps_app.adapters.web.api import create_app
    from fastapi.testclient import TestClient
    from sqlalchemy import URL

    with tempfile.TemporaryDirectory(prefix="aps-runtime-check-") as temporary, patch.dict(os.environ, {
        "MISSION_PLANNER_DATA": temporary,
        "APS_DATABASE_URL": str(URL.create("sqlite", database=str(Path(temporary) / "aps.sqlite"))),
    }):
        # Exercise first login with an isolated secret, even when the operator mounted a real one.
        secret = Path(temporary) / 'bootstrap_admin_password'
        secret.write_text('temporary-local-check-password')
        with patch('aps_app.adapters.auth.auth.ADMIN_SECRET', secret):
            app = create_app(temporary, authentication_mode="password", allow_insecure_lan=True, allowed_hosts=["testserver"])
        with TestClient(app) as client:
            response = client.get("/health")
            if response.status_code != 200 or response.json() != {"service": "mission-planner", "status": "ok"}:
                raise RuntimeError("2469_CHECK_APP_HEALTH: HTTP health не подтвердил идентичность приложения")
            if client.get("/api/catalogue").status_code != 401:
                raise RuntimeError("2472_CHECK_CATALOGUE_AUTH: Каталог должен требовать входа")
            redirect = client.get('/', follow_redirects=False)
            if redirect.status_code != 307 or redirect.headers.get('location') != '/workbench/':
                raise RuntimeError('2468_CHECK_APP_ENTRY: Корень приложения должен открывать единственную React-оболочку')
            if any(path.is_relative_to(app_package / 'legacy_views') or path.is_relative_to(app_package / 'ui') for path in app_files):
                raise RuntimeError('2490_CHECK_OBSOLETE_UI: Устаревшая оболочка попала в wheel')
            target = app_package / 'web_assets/index.html'
            response = client.get('/workbench/')
            policy = response.headers.get('Content-Security-Policy', '')
            nonce = re.search(r"(?:^|;\s*)style-src 'self' 'nonce-([A-Za-z0-9_-]{32})';", policy)
            if not nonce or target not in app_files or response.status_code != 200:
                raise RuntimeError('2477_CHECK_EDITOR_STYLE: Не удалось проверить страницу редактора и политику стилей')
            tag = f'<meta name="aps-style-nonce" content="{nonce[1]}">'.encode()
            expected = target.read_bytes().replace(b'</head>', tag + b'</head>', 1)
            if tag not in expected or response.content != expected:
                raise RuntimeError('2529_CHECK_WORKBENCH_CONTENT: UI не соответствует wheel: /workbench/')
            response = client.post("/api/session/login", json={"username": "admin", "password": "temporary-local-check-password"})
            if response.status_code != 200:
                raise RuntimeError("2482_CHECK_HTTP_LOGIN: Не удалось войти в временный HTTP экземпляр")
            client.headers["x-csrf-token"] = response.json()["csrf_token"]
            response = client.get("/api/catalogue")
            if response.status_code != 200:
                raise RuntimeError("2487_CHECK_MSB_CATALOGUE: Не удалось получить каталог MSB")
            catalogue = response.json()
            entries = catalogue["configuration_help"]["entries"]
            engines = catalogue["engines"]
            if not entries or not engines or any(not item["domains"] for item in engines):
                raise RuntimeError("2470_CHECK_APP_PLUGINS: Неполный каталог справки или доменных плагинов")
            if not {'run_pipeline', 'run_training_pipeline'} <= set(catalogue['public_operations']):
                raise RuntimeError('2479_CHECK_GRAPH_OPERATIONS: Нет общих операций пользовательского графа')
            if client.get("/api/projects").json() != []:
                raise RuntimeError("2513_CHECK_STORAGE_NOT_EMPTY: Проверка должна использовать пустое временное хранилище")
            project = client.post("/api/v1/projects", json={"title": "Проверка документации"})
            project.raise_for_status()
            reader = "/api/v1/projects/" + project.json()["project_id"] + "/reference/document"
            for identifier in ("docs/app/deployment/CONTAINER.md", "docs/planner/external_modules/GDS.md",
                               "docs/planner/external_modules/SOAP.md", "tutorials/antenna/01_hierarchy.py"):
                response = client.get(reader, params={"id": identifier})
                response.raise_for_status()
                document = response.json()
                if document["id"] != identifier or not document["content"].strip():
                    raise RuntimeError(f"2497_CHECK_REFERENCE_MISSING: В документации проекта отсутствует материал {identifier}")
    return {'schema': 'installed-app-runtime-check-1.0', 'status': 'passed', 'package_version': version,
            'app_version': app_version, 'app_files_verified': len(app_files),
            'application_source': application_source, 'planner_source': planner_source,
            'package_root': str(package), 'wheel_files_verified': len(files),
            'configuration_entries': len(entries), 'engines': len(engines),
            'docs_checked': True, 'scientific_jobs_started': 0}



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-planner-revision", "--expected-revision", dest="expected_revision",
                        help="Optional planner dependency revision; independent of the application revision")
    arguments = parser.parse_args()
    print(json.dumps(check(expected_revision=arguments.expected_revision), ensure_ascii=False, indent=2))
