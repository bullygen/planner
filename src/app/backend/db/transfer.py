"""Copy a stopped SQLite metadata store to an empty PostgreSQL installation."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile

from sqlalchemy import Integer, String, func, inspect, select, text
from sqlalchemy.engine import make_url

from aps_app.db.database import Database
from aps_app.db.schema import jobs, metadata, resource_reservations, revisions
from planner.domain.jobs import artifact_references
from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore, digest, json_bytes


def rows(connection, table):
    order = []
    for column in table.primary_key.columns:
        if isinstance(column.type, String):
            collation = "C" if connection.dialect.name == "postgresql" else "BINARY"
            order.append(column.collate(collation))
        else:
            order.append(column)
    if not order:
        raise PlannerError(
            "METADATA_LAYOUT_INVALID", "Для сверки таблицы нужен устойчивый ключ", table=table.name
        )
    return connection.execute(select(table).order_by(*order).execution_options(yield_per=4)).mappings()


def encode(row):
    return json_bytes(
        [
            {"sha256": hashlib.sha256(value).hexdigest(), "bytes": len(value)}
            if isinstance(value, (bytes, memoryview))
            else value
            for value in row.values()
        ]
    )


def fingerprint(connection):
    tables = {}
    for table in metadata.sorted_tables:
        h = hashlib.sha256()
        count = 0
        for item in rows(connection, table):
            value = encode(item)
            h.update(len(value).to_bytes(8, "big"))
            h.update(value)
            count += 1
        tables[table.name] = {"rows": count, "sha256": h.hexdigest()}
    return {
        "revision": connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one(),
        "tables": tables,
    }


def copy_rows(source, target, table):
    batch, size = [], 0
    for row in rows(source, table):
        batch.append(dict(row))
        size += sum(len(value) for value in row.values() if isinstance(value, (bytes, str, memoryview)))
        if len(batch) >= 128 or size >= 1024**2:
            target.execute(table.insert(), batch)
            batch, size = [], 0
    if batch:
        target.execute(table.insert(), batch)


def advance_sequences(connection):
    for table in metadata.tables.values():
        keys = list(table.primary_key.columns)
        if len(keys) != 1 or not isinstance(keys[0].type, Integer):
            continue
        column = keys[0]
        sequence = connection.scalar(
            text("SELECT pg_get_serial_sequence(:table,:column)"),
            {"table": table.name, "column": column.name},
        )
        if sequence:
            maximum = connection.scalar(select(func.max(column)))
            connection.execute(
                text("SELECT setval(CAST(:seq AS regclass),:value,:called)"),
                {
                    "seq": sequence,
                    "value": max(1, maximum or 1),
                    "called": maximum is not None and maximum >= 1,
                },
            )


def transfer(source_path, destination_url, *, data_root, apply=False, expected_digest=None):
    path = Path(source_path).resolve(strict=True)
    if not destination_url or make_url(destination_url).get_backend_name() != "postgresql":
        raise PlannerError("METADATA_TARGET_REQUIRED", "Цель переноса задаётся PostgreSQL URL")
    if apply and not expected_digest:
        raise PlannerError("METADATA_DIGEST_REQUIRED", "Для применения укажите отпечаток dry-run")
    mode = "rw" if apply else "ro"
    with (
        tempfile.TemporaryDirectory(prefix="aps-metadata-") as temp,
        closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=5)) as guard,
    ):
        if apply:
            guard.execute("BEGIN IMMEDIATE")  # Exclude a concurrent writer until the target commit.
        known = set(metadata.tables) | {"alembic_version"}
        source_tables = {
            r[0]
            for r in guard.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        if not {"jobs", "alembic_version"} <= source_tables or source_tables - known:
            raise PlannerError("METADATA_LAYOUT_INVALID", "Нужна база APS с зарегистрированными таблицами")
        snapshot = Path(temp) / "source.sqlite"
        with (
            closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as reader,
            closing(sqlite3.connect(snapshot)) as out,
        ):
            reader.backup(out)
            if out.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise PlannerError("METADATA_INTEGRITY", "Проверка целостности копии SQLite не прошла")
        with (
            closing(Database.sqlite(snapshot)) as src,
            closing(Database.sqlite(Path(temp) / "blank.sqlite")) as blank,
            closing(Database(destination_url, migrate=False)) as dst,
            src.transaction() as original,
        ):
            if original.scalar(
                select(func.count()).select_from(jobs).where(jobs.c.status == "RUNNING")
            ) or original.scalar(
                select(func.count())
                .select_from(resource_reservations)
                .where(resource_reservations.c.released_at.is_(None))
            ):
                raise PlannerError("METADATA_BUSY", "Остановите активные исполнения перед переносом")
            source = fingerprint(original)
            store = ProjectStore(data_root)
            checked_files = 0
            refs = select(
                revisions.c.project_id,
                revisions.c.snapshot_ref,
                revisions.c.journal_ref,
                revisions.c.source_refs,
                revisions.c.prepared_refs,
                revisions.c.model_inputs_ref,
            )
            for project, *fields in original.execute(refs.execution_options(yield_per=4)):
                if not (store.project_path(project) / "project.json").is_file():
                    raise PlannerError(
                        "METADATA_PROJECT_FILES_REQUIRED", "Нет каталога принятого проекта", project=project
                    )
                for raw in fields:
                    for ref in artifact_references(json.loads(raw) if raw else {}):
                        store.artifact_path(project, ref)
                        checked_files += 1
            source_digest = digest(source)
            if expected_digest and expected_digest != source_digest:
                raise PlannerError("METADATA_SOURCE_CHANGED", "Исходные метаданные расходятся с dry-run")
            with blank.transaction() as connection:
                initial = fingerprint(connection)
            report = {
                "source_digest": source_digest,
                "schema_revision": source["revision"],
                "revision_file_refs_checked": checked_files,
                "rows": {key: r["rows"] for key, r in source["tables"].items()},
            }
            tables = set(inspect(dst.engine).get_table_names())
            if tables and tables != known:
                raise PlannerError(
                    "METADATA_TARGET_INCOMPATIBLE", "Нужна пустая база PostgreSQL либо текущая схема APS"
                )
            if not tables:
                if not apply:
                    return {**report, "status": "READY"}
                dst.migrate()
            with dst.transaction(write=apply) as target:
                if not apply:
                    target.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                if apply:
                    names = ",".join(target.dialect.identifier_preparer.quote(name) for name in sorted(known))
                    target.exec_driver_sql("LOCK TABLE " + names + " IN ACCESS EXCLUSIVE MODE")
                current = fingerprint(target)
                if current == source:
                    return {**report, "status": "ALREADY_IMPORTED"}
                if current != initial:
                    raise PlannerError(
                        "METADATA_TARGET_NOT_EMPTY", "Целевая база содержит собственные метаданные"
                    )
                if not apply:
                    return {**report, "status": "READY"}
                for table in reversed(metadata.sorted_tables):
                    target.execute(table.delete())
                for table in metadata.sorted_tables:
                    copy_rows(original, target, table)
                if fingerprint(target) != source:
                    raise PlannerError(
                        "METADATA_INTEGRITY", "Содержимое PostgreSQL расходится с копией SQLite"
                    )
                advance_sequences(target)
            return {**report, "status": "IMPORTED"}
