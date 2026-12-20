"""Initialize metadata from operator-selected, installed OCI manifests inside the control image."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from sqlalchemy import select

from aps_app.adapters.cli import CommandParser
from aps_app.adapters.auth.auth import AuthStore
from aps_app.projects.catalogue.manifest import validate_environment
from aps_app.projects.catalogue.store import EnvironmentStore
from aps_app.db.database import Database
from aps_app.db.schema import accounts
from aps_app.jobs.queue.resources import ResourceStore
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore, safe_path


def import_models(data, source):
    selected = [relative for relative in ("soap/Files", "ariadna") if (source / relative).is_dir()]
    if not selected:
        raise PlannerError("MODEL_TABLE_MISSING", "В model_inputs нужны soap/Files или ariadna")
    store = ProjectStore(data)
    project = "model-inputs"
    root = store.project_path(project)
    if not (root / "project.json").exists():
        store.create(project, title="Исходные таблицы моделей")
    with store.lock(project), tempfile.TemporaryDirectory(dir=root / "tmp") as temporary:
        additions = []
        for relative in selected:
            for path in sorted((source / relative).iterdir()):
                if path.is_symlink() or not path.is_file():
                    raise PlannerError("MODEL_TABLE_INVALID", "В каталоге таблиц нужен обычный файл: " + path.name)
                target = safe_path(root, f"models/{relative}/{path.name}")
                if target.exists():
                    if path.samefile(target):
                        continue
                    with path.open("rb") as incoming, target.open("rb") as existing:
                        if (
                            hashlib.file_digest(incoming, "sha256").digest()
                            != hashlib.file_digest(existing, "sha256").digest()
                        ):
                            raise PlannerError("MODEL_TABLE_CONFLICT", "В хранилище уже другая версия таблицы: " + path.name)
                else:
                    staged = Path(temporary) / str(len(additions))
                    shutil.copyfile(path, staged)
                    additions.append((staged, target))
        for staged, target in additions:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.link(staged, target)


def initialize(data, manifest, identifier, pool, capacity, password_file, *, previous_pool=None):
    manifest = validate_environment(manifest)
    if not manifest.get("image_ref") or manifest["delivery"] != "installed":
        raise PlannerError(
            "ENVIRONMENT_NOT_INSTALLED", "Для изолированного пула требуется установленный образ с digest"
        )
    with closing(Database.for_root(data)) as database:
        auth = AuthStore(data, database=database)
        with database.transaction() as connection:
            empty = connection.execute(select(accounts).limit(1)).first() is None
        if empty:
            auth.create_user("admin", password_file.read_text().rstrip("\r\n"), "admin", bootstrap=True)
        registry = EnvironmentStore(database)
        try:
            existing = registry.get(identifier)
        except PlannerError as error:
            if error.code != "0384_ENVIRONMENT_NOT_FOUND":
                raise
            existing = registry.publish(identifier, manifest, label="Вычисления APS")
        if existing["manifest_digest"] != manifest["digest"] or not existing["enabled"]:
            raise PlannerError(
                "ENVIRONMENT_REVISION_CONFLICT", "Закреплённая запись окружения изменена администратором"
            )
        resources = ResourceStore(database)
        desired = {
            "capacity": capacity,
            "kinds": ["worker", "trainer"],
            "environments": [manifest["engine_digest"]],
            "executor": "podman",
            "enabled": True,
        }
        current = next((item for item in resources.snapshot()["pools"] if item["id"] == pool), None)
        if current is not None:
            current = {**current, "kinds": sorted(current["kinds"])}
        desired["kinds"] = sorted(desired["kinds"])
        if current is None or any(current.get(key) != value for key, value in desired.items()):
            if current is not None and (
                not previous_pool or any(current.get(key) != value for key, value in previous_pool.items())
            ):
                raise PlannerError(
                    "RESOURCE_REVISION_CONFLICT", "Настройки пула отличаются от предыдущего выпуска"
                )
            resources.configure_pool(pool, expected_revision=current["revision"] if current else 0, **desired)
        return {
            "environment_id": identifier,
            "revision": existing["revision"],
            "manifest_digest": manifest["digest"],
            "pool": pool,
        }


def main():
    parser = CommandParser(description=__doc__)
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--environment-id", required=True)
    parser.add_argument("--pool", required=True)
    parser.add_argument("--capacity", required=True, type=json.loads)
    parser.add_argument("--previous-pool", type=json.loads)
    parser.add_argument("--password-file", required=True, type=Path)
    parser.add_argument("--model-inputs", type=Path)
    parser.add_argument("--sqlite-source", type=Path)
    args = parser.parse_args()
    if args.sqlite_source:
        from aps_app.db.transfer import transfer

        url = os.environ.get("APS_DATABASE_URL")
        preview = transfer(args.sqlite_source, url, data_root=args.data_root)
        print(
            json.dumps(
                transfer(
                    args.sqlite_source,
                    url,
                    data_root=args.data_root,
                    apply=True,
                    expected_digest=preview["source_digest"],
                )
            )
        )
    if args.model_inputs:
        import_models(args.data_root, args.model_inputs)
    print(
        json.dumps(
            initialize(
                args.data_root,
                json.loads(args.manifest.read_bytes()),
                args.environment_id,
                args.pool,
                args.capacity,
                args.password_file,
                previous_pool=args.previous_pool,
            )
        )
    )


if __name__ == "__main__":
    main()
